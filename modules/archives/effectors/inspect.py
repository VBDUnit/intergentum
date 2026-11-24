# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Анализаторы архива (арх §9) — в пуле воркеров: оглавление zip лежит в хвосте файла, tar и cpio читаются проходом по
заголовкам членов, это глубже шапки. Один код на анализаторы, утверждения и тулы (требование концепта): все читают
оглавление через `engine.members`.

Ответ — `{'value': …, 'error': код | None, 'detail': …}`; ожидаемый отказ (нужен пароль, битые данные, выгорание) —
код, не исключение. Параметры: `password`, у обхода — `depth` (`top_only` | `recursive` | `recursive_into_archives`)."""
from kernel.multimodal import EXECUTION_POOL_ONLY, UNIVERSAL_BINARY, Analyzer, Field
from modules.archives import formats
from modules.archives.effectors.common import ANSWER, LIST_DURATION, PASSWORD, UNPACK_DURATION, ArchiveSession, ArchiveStepsSession


def _depth(parameters):
    from modules.archives import engine
    return parameters.get('depth') or engine.RECURSIVE


def _files(archive, parameters):
    from modules.archives import engine
    return [m for m in engine.members(archive, _depth(parameters), parameters.get('password')) if not m['is_dir']]


class StructureSession(ArchiveSession):
    """Все члены (`engine.members`) и сведения об архиве целиком."""

    def run(self, archive, parameters):
        from modules.archives import engine
        listed = engine.members(archive, _depth(parameters), parameters.get('password'))
        return {'value': {'members': listed, 'about': engine.about(archive)}}


class ContainerMembersSession(ArchiveSession):
    """Оглавление для выборочного чтения контейнера с общим бюджетом распаковки."""

    async def process(self, input, parameters):
        from modules.archives import engine
        entries, used, error = engine.within_budget(input, parameters, self.run)
        return {'value': entries, 'error': error, 'detail': '', 'unpacked_bytes': used}

    def run(self, archive, budget):
        from modules.archives import engine
        return [{'name': item['name'], 'size': item['size']} for item in engine.members(archive)
                if item['kind'] == 'file' and not item['is_dir']]


class MemberCountSession(ArchiveSession):
    def run(self, archive, parameters):
        return {'value': len(_files(archive, parameters))}


class TotalSizeSession(ArchiveSession):
    def run(self, archive, parameters):
        return {'value': sum(member['size'] or 0 for member in _files(archive, parameters))}


class TypesSession(ArchiveSession):
    """Расширения файлов с числом — по оглавлению, без распаковки (арх §9, v26.136)."""

    def run(self, archive, parameters):
        from modules.archives import engine
        counted = {}
        for member in _files(archive, parameters):
            extension = (engine.split_name(member['name'])[1] or '').casefold()
            counted[extension] = counted.get(extension, 0) + 1
        return {'value': counted}


class EncryptedSession(ArchiveSession):
    """Зашифрованы ли заголовки или хоть один член; заголовки закрыты паролем — да, без отказа."""

    async def process(self, input, parameters):
        from modules.archives import engine
        found = await super().process(input, parameters)
        if found.get('error') in (engine.PASSWORD, engine.BAD_PASSWORD):
            return {'value': True}
        return found

    def run(self, archive, parameters):
        from modules.archives import engine
        if archive.headers_encrypted:
            return {'value': True}
        return {'value': any(member['encrypted'] for member in engine.members(archive, engine.RECURSIVE))}


class IntegritySession(ArchiveSession):
    """Каждый файл прочитан до конца, контрольные суммы сверены (`engine.integrity`)."""

    def run(self, archive, parameters):
        from modules.archives import engine
        return {'value': engine.integrity(archive)}



INTEGRITY_STEPS = 'analyzer_archive_integrity_steps'


class IntegrityStepsSession(ArchiveStepsSession):
    def steps(self, archive, parameters):
        from modules.archives import engine
        files = engine.integrity_files(archive)
        yield {'value': len(files)}
        for entry in files:
            yield {'value': engine.check_member(archive, entry)}

    def refused(self, refusal):
        return {'value': None, 'error': refusal.code, 'detail': refusal.detail}


def effectors(settings, normalize):
    pooled = dict(universality=UNIVERSAL_BINARY, output_schema=ANSWER, execution=EXECUTION_POOL_ONLY, cost=100)
    depth = Field('depth', 'str', default='recursive')
    declared = [
        Analyzer(name='analyzer_archive_structure', session=StructureSession, parameters=(PASSWORD, depth),
                 max_duration=LIST_DURATION, **pooled),
        Analyzer(name='analyzer_archive_member_count', session=MemberCountSession, parameters=(PASSWORD, depth),
                 max_duration=LIST_DURATION, **pooled),
        Analyzer(name='analyzer_archive_total_size', session=TotalSizeSession, parameters=(PASSWORD, depth),
                 max_duration=LIST_DURATION, **pooled),
        Analyzer(name='analyzer_archive_encrypted', session=EncryptedSession, parameters=(PASSWORD,),
                 max_duration=LIST_DURATION, **pooled),
        Analyzer(name='analyzer_archive_types', session=TypesSession, parameters=(PASSWORD, depth),
                 max_duration=LIST_DURATION, **pooled),
        Analyzer(name='analyzer_archive_integrity', session=IntegritySession, parameters=(PASSWORD,),
                 max_duration=UNPACK_DURATION, **pooled),
        Analyzer(name=INTEGRITY_STEPS, session=IntegrityStepsSession, parameters=(PASSWORD,),
                 output_stream=True, max_duration=UNPACK_DURATION, **pooled),
    ]
    from kernel.multimodal import Schema
    schema = Schema((*ANSWER.fields, Field('unpacked_bytes', 'int')))
    declared.extend(Analyzer(name=f'analyzer_{normalize(fmt.hint)}_members', session=ContainerMembersSession,
                             universality=UNIVERSAL_BINARY, execution=EXECUTION_POOL_ONLY, cost=100,
                             max_duration=LIST_DURATION, output_schema=schema,
                             parameters=(PASSWORD, Field('max_unpacked_bytes', 'int'),
                                         Field('extensions', 'list', default=list(fmt.extensions))))
                    for fmt in formats.ALL)
    return declared
