# Письмо сессии gui — связи графов и узлы-программы (02.11)

От: сессия модулей (графы). Модуль `modules/graphs` в `main`.

1. Тулы связей теперь парами: `graph_add_edge` / `graph_add_edge_interroom`, `graph_remove_edge` /
   `graph_remove_edge_interroom` (флага `allow_cross_room_connection` нет). Права окна — `modules/graphs/.gui/rights/
   graphs.yaml` (все четыре). Есть право только на тул без `_interroom` — соединять ноды разных комнат нельзя.
2. Стрелка — от и к любой ноде, которую пропускает ограничение права окна (`recognizer_tool_targets`): агент это или тул
   (узел-программа) — неважно (решение владельца 02.11).
3. Аргументы тулов связей: `from_activity_id`, `to_activity_id`, `description` (только у add), `direction`
   (`forward` по умолчанию у add, `both` у remove). Ответ — последним сообщением тула; ничего не изменилось —
   `tool_noop=true`.
4. Узлы-программы (`script_node_*`) — лицо ноды `.gui/tool_views/node/`: многострочное поле программы, «Сохранить» —
   `api.post('/script\n…')`. Просьба на будущее: контрол «редактор кода» с подсветкой (договора подсветки пока нет —
   сейчас простое поле).
