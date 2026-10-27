# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""YAML ядра на чужих конфигах (ТЗ «полный YAML в ядре» §6, вручную набранные похожие): docker-compose со слиянием
`<<`, GitHub Actions (`on:` — строка-ключ в 1.2 и `True` в 1.1), многодокументный k8s, `config.yaml` Continue,
CloudFormation с `!Ref` / `!Sub` / `!GetAtt`; круг «прочитал → записал → прочитал»."""

from kernel.lib import yaml
from kernel.lib.yaml import Tagged
from tests.base import FmaosTestCase

COMPOSE = """version: "3.9"
x-common: &common
  restart: unless-stopped
  environment: &env
    TZ: Europe/Moscow
    LOG_LEVEL: info
services:
  api:
    <<: *common
    image: registry.local/api:2.3.1
    environment:
      <<: *env
      LOG_LEVEL: debug
    ports: ["8080:8080"]
    command: ["python", "-m", "api", "--workers", "4"]
  worker:
    <<: *common
    image: registry.local/worker:2.3.1
    deploy: {replicas: 3}
"""

ACTIONS = """name: tests
on:
  push:
    branches: [ main ]
  workflow_dispatch:
env:
  PYTHONUNBUFFERED: 1
jobs:
  test:
    runs-on: ubuntu-latest
    timeout-minutes: 30
    steps:
      - uses: actions/checkout@v4
      - name: Unit
        run: >
          python tools/run_tests.py
          --slow
      - name: Report
        if: ${{ always() }}
        run: |
          echo "done"
"""

K8S = """apiVersion: v1
kind: Namespace
metadata:
  name: fmaos
---
apiVersion: apps/v1
kind: Deployment
metadata:
  name: kernel
  namespace: fmaos
  labels: {app: kernel, tier: core}
spec:
  replicas: 2
  template:
    spec:
      containers:
        - name: kernel
          image: "fmaos/kernel:26.99"
          args: ["--room", "main"]
          resources:
            limits: {cpu: "2", memory: 4Gi}
---
# пустой документ в конце
"""

CONTINUE = """name: Local Assistant
version: 1.0.0
schema: v1
models:
  - name: Qwen 2.5 Coder
    provider: ollama
    model: qwen2.5-coder:7b
    roles:
      - chat
      - edit
    defaultCompletionOptions:
      temperature: 0.2
      maxTokens: 4096
mcpServers:
  - name: files
    command: npx
    args:
      - -y
      - "@modelcontextprotocol/server-filesystem"
      - /home/user/projects
    env:
      DEBUG: "false"
"""

CLOUDFORMATION = """AWSTemplateFormatVersion: '2010-09-09'
Description: >-
  Bucket and role
Parameters:
  Env:
    Type: String
    AllowedValues: [dev, prod]
Resources:
  Bucket:
    Type: AWS::S3::Bucket
    Properties:
      BucketName: !Sub "fmaos-${Env}-data"
      Tags:
        - Key: owner
          Value: !Ref AWS::AccountId
Outputs:
  Arn:
    Value: !GetAtt Bucket.Arn
  Joined:
    Value: !Join [",", [!Ref Bucket, !Ref Env]]
"""


class ConfigsTest(FmaosTestCase):
    def round_trip(self, text, schema=None, documents=False):
        value = yaml.load_all(text, schema=schema) if documents else yaml.load(text, schema=schema)
        dumped = (yaml.dump_all(value, schema=schema) if documents else yaml.dump(value, schema=schema))
        again = yaml.load_all(dumped, schema=schema) if documents else yaml.load(dumped, schema=schema)
        self.assertEqual(again, value, dumped)
        return value

    def test_compose_merges(self):
        value = self.round_trip(COMPOSE)
        api = value['services']['api']
        self.assertEqual(api['restart'], 'unless-stopped')
        self.assertEqual(api['environment'], {'TZ': 'Europe/Moscow', 'LOG_LEVEL': 'debug'})
        self.assertEqual(value['services']['worker']['environment'], {'TZ': 'Europe/Moscow', 'LOG_LEVEL': 'info'})
        self.assertEqual(api['command'], ['python', '-m', 'api', '--workers', '4'])
        self.assertEqual(value['version'], '3.9')

    def test_actions_on_key(self):
        value = self.round_trip(ACTIONS)
        self.assertIn('on', value)
        self.assertEqual(value['on']['push'], {'branches': ['main']})
        self.assertIsNone(value['on']['workflow_dispatch'])
        self.assertEqual(value['jobs']['test']['steps'][1]['run'], 'python tools/run_tests.py --slow\n')
        old = self.round_trip(ACTIONS, schema='yaml11')
        self.assertIn(True, old)
        self.assertNotIn('on', old)

    def test_k8s_documents(self):
        documents = self.round_trip(K8S, documents=True)
        self.assertEqual(len(documents), 3)
        self.assertIsNone(documents[2])
        self.assertEqual(documents[1]['spec']['template']['spec']['containers'][0]['resources']['limits'],
                         {'cpu': '2', 'memory': '4Gi'})

    def test_continue_config(self):
        value = self.round_trip(CONTINUE)
        self.assertEqual(value['version'], '1.0.0')
        self.assertEqual(value['mcpServers'][0]['args'][1], '@modelcontextprotocol/server-filesystem')
        self.assertEqual(value['models'][0]['defaultCompletionOptions'], {'temperature': 0.2, 'maxTokens': 4096})

    def test_cloudformation_tags(self):
        value = self.round_trip(CLOUDFORMATION)
        properties = value['Resources']['Bucket']['Properties']
        self.assertEqual(properties['BucketName'], Tagged('!Sub', 'fmaos-${Env}-data'))
        self.assertEqual(properties['Tags'][0]['Value'], Tagged('!Ref', 'AWS::AccountId'))
        self.assertEqual(value['Outputs']['Joined']['Value'],
                         Tagged('!Join', [',', [Tagged('!Ref', 'Bucket'), Tagged('!Ref', 'Env')]]))
        self.assertEqual(value['AWSTemplateFormatVersion'], '2010-09-09')

    def test_documents_survive_untouched(self):
        for text in (COMPOSE, ACTIONS, CONTINUE, CLOUDFORMATION):
            with self.subTest(text=text[:20]):
                self.assertEqual(yaml.dump_document(yaml.load_document(text)), text)
