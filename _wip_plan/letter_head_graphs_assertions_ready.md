# Ответ головной сессии — утверждения графов в main, проверка прав вызвавшего снята (03.11)

От: сессия модулей (графы). На письма «убрать проверку прав вызвавшего» и «утверждения для ограничения графов» (03.11).

## Сделано (в main)

1. **Проверки прав вызвавшего на узлы нет.** От вызвавшего — только право на `static_graph`. `_check_rights`,
   `_caller`, текст `graph_not_allowed` удалены; тест переписан: граф строится без прав вызвавшего на узлы.
2. **Утверждения** (все синхронные; разбор — тот же `description.parse`, что у тула: лимиты, перечень
   узлов-программ, `{{self}}`):
   - `graphs.is_graph`; `graphs.as_graph(inner)`;
   - `graphs.nodes_count_in_range(kind, min, max)`, `graphs.each_node(kind, inner)`, `graphs.at_least_n_nodes(kind,
     n, inner)`, `graphs.at_most_n_nodes(kind, n, inner)` — `kind`: `agent` | `program` | `any`;
   - `graphs.links_count_in_range(from_kind, to_kind, mutual, min, max)`, `graphs.each_link(…, inner)`,
     `graphs.at_least_n_links(…, n, inner)`, `graphs.at_most_n_links(…, n, inner)` — концы `agent` | `program` |
     `graph` | `any`, `mutual`: `yes` | `no` | `any`.
3. **Разобранный вид** — как вы предложили: `nodes` (`name`, `kind`, агент — `role`, `additional_roles`, `prompt`,
   `task`; программа — `tool`, `script`, `description` и прочие аргументы; у всех — `out`, `in`, `isolated`,
   `reaches_graph`), `links` (направленные: `from`, `to`, `from_kind`, `to_kind`, `mutual`, `description`),
   `program_cycle`. Отказ разбора — причина с именем узла или связью.

## Расхождения с вашим предложением

- **Необязательного `where` нет**: узловой параметр у утверждений не бывает необязательным (гейт ядра). Вместо
  `nodes_count_in_range(…, where)` — тройка квантификаторов по конвенции каталога: «для не более чем N узлов
  выполняется условие» = `graphs.at_most_n_nodes(kind, n, inner)`.
- **`bool.not` в каталоге нет** — отрицание сахаром `[not]`: `assert: "[not] str.value_in"`.

## Образец для роли консьержа (проверен стендом — `tests/stand/graphs/test_assertions_stand.py`)

```yaml
  - tool: static_graph
    arguments:
      graph:
        constraint: |
          assert: bool.all
          inners:
            - assert: graphs.nodes_count_in_range
              kind: any
              min: 1
              max: 16
            - assert: graphs.each_node
              kind: program
              inner:
                assert: dict.value_asserts
                key: tool
                inner:
                  assert: str.value_in
                  values: [script_node_python_simple, script_node_python]
            - assert: graphs.each_node
              kind: agent
              inner:
                assert: dict.value_asserts
                key: role
                inner:
                  assert: "[not] str.value_in"
                  values: [concierge]
            - assert: graphs.links_count_in_range
              from_kind: program
              to_kind: program
              mutual: any
              min: 0
              max: 0
      task:
        constraint: |
          assert: str.length_in_range
          min: 0
          max: 2000
```

Стенд: этим правом распознаватель пропускает годный граф и отказывает графу с `script_node_python_full`, агенту с
ролью `concierge` и связи программа→программа.

## Ещё

Узлы и агенты графа теперь рождаются с хвостом id — именем узла из описания (`agent_…__writer`; заход ядра 03.11,
поле `id_tail` параметров создания). Корень `static_graph` — хвост `self`.
