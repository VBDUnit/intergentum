# Глоссарий имён системы (генерируется `tools/registries/glossary.py`; руками не править)

Источник имени — обратные кавычки в канонических документах и определения в коде. Имя, которое не выделено кавычками, в реестр не попадает: угадывать по прозе генератор не умеет и не должен.

| Вид | Имён |
|---|---|
| Функции ядра | 390 |
| Классы ядра | 32 |
| Глобальные переменные ядерного сегмента | 5 |
| Акты внешнего взаимодействия | 151 |
| Утверждения | 277 |
| Эффекторы | 124 |
| Тулы | 309 |
| События смысловые | 44 |
| События производные | 179 |
| События модулей | 28 |
| Ключи меты | 134 |
| Настройки | 640 |
| Оповещения | 249 |
| Модули | 46 |
| **Конфликты** | **54** |

### Пропущено по правилам

Не «потерялось», а отсеяно данными: упоминание снесённого (маркер в том же предложении), метка архитектора, семейное упоминание при существующей полной форме.

- метка: `kernel_review`
- настройка ядра: `kernel_clock_period_ms`, `kernel_integrity_check`
- семейное упоминание: `kernel_find_acts`, `kernel_render_text`
- снесено: `kernel_substitute_global_variables`

## Функции ядра

_имя несёт класс операции: `kernel_<смысл>_<класс>`_

| Имя | Док | Код | Примечание |
|---|---|---|---|
| `kernel_accept_module_settings_atomic` | docs_ru/canon/architecture/kernel/architecture_060_modules.md, docs_ru/canon/architecture/modules/architecture_module_hardware.md, docs_ru/dev/events_catalog_scopes.md | kernel/modules/context.py:256, kernel/modules/manager.py:472, kernel/modules/protocol.py:35 |  |
| `kernel_account_cold_read_atomic` | docs_ru/canon/architecture/kernel/architecture_010_message.md | kernel/blocks/manager.py:1077 |  |
| `kernel_act_exists_atomic` | docs_ru/canon/architecture/kernel/architecture_041_external_acts.md | kernel/acts/manager.py:407, kernel/modules/context.py:635, kernel/modules/protocol.py:189 |  |
| `kernel_activities_exist_by_text_atomic` | — | kernel/activities/manager.py:643 |  |
| `kernel_activity_exists_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:637, kernel/modules/context.py:790, kernel/modules/protocol.py:245 |  |
| `kernel_add_message_atomic` | docs_ru/canon/architecture/kernel/architecture_020_activity.md, docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_050_events.md, docs_ru/canon/architecture/modules/architecture_module_basic_tools.md, docs_ru/canon/architecture/modules/architecture_module_forwarding.md, docs_ru/canon/architecture/modules/architecture_module_hints.md, docs_ru/canon/architecture/modules/architecture_module_interroom.md, docs_ru/canon/architecture/modules/architecture_module_mail.md, docs_ru/canon/architecture/modules/architecture_module_messengers.md, docs_ru/dev/events_catalog_scopes.md | kernel/activities/manager.py:1884, kernel/modules/context.py:794, kernel/modules/protocol.py:247 |  |
| `kernel_add_message_if_absent_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_070_lifecycle.md, docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | kernel/activities/manager.py:1899, kernel/modules/context.py:803, kernel/modules/protocol.py:459 |  |
| `kernel_add_multi_messages_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_basic_tools.md, docs_ru/canon/architecture/modules/architecture_module_inference_effectors.md, docs_ru/canon/architecture/modules/architecture_module_mail.md, docs_ru/canon/architecture/modules/architecture_module_messengers.md | kernel/activities/manager.py:1937, kernel/modules/context.py:811, kernel/modules/protocol.py:251 |  |
| `kernel_add_tool_call_message_atomic` | docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md | — |  |
| `kernel_add_universe_message_atomic` | docs_ru/canon/architecture/kernel/architecture_010_message.md, docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_gui.md | kernel/activities/manager.py:1888, kernel/modules/context.py:798, kernel/modules/protocol.py:249 |  |
| `kernel_adopt_block_atomic` | docs_ru/canon/architecture/kernel/architecture_010_message.md | kernel/blocks/manager.py:392 |  |
| `kernel_advance_world_epoch_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:427 |  |
| `kernel_append_chunk_atomic` | docs_ru/canon/architecture/kernel/architecture_010_message.md, docs_ru/canon/architecture/kernel/architecture_020_activity.md, docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_inference.md, docs_ru/canon/architecture/modules/architecture_module_recognizer.md, docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md, docs_ru/dev/events_catalog_scopes.md | kernel/activities/manager.py:2049, kernel/modules/context.py:815, kernel/modules/protocol.py:254 |  |
| `kernel_apply_feed_change_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | kernel/activities/manager.py:1317, kernel/modules/context.py:807, kernel/modules/protocol.py:461 |  |
| `kernel_apply_snapshot_to_room_async` | docs_ru/canon/architecture/kernel/architecture_030_room.md, docs_ru/canon/architecture/kernel/architecture_090_snapshots.md | kernel/modules/context.py:404, kernel/modules/protocol.py:92, kernel/snapshots/manager.py:701 |  |
| `kernel_assertion_exists_atomic` | docs_ru/canon/architecture/kernel/architecture_042_rules_engine.md | kernel/modules/context.py:1310, kernel/modules/protocol.py:463, kernel/rules/engine.py:242 |  |
| `kernel_assertion_tree_has_async_nodes_atomic` | docs_ru/canon/architecture/kernel/architecture_042_rules_engine.md | kernel/modules/context.py:1314, kernel/modules/protocol.py:465, kernel/rules/engine.py:275 |  |
| `kernel_assertion_tree_replace_async_nodes_non_atomic` | docs_ru/canon/architecture/kernel/architecture_042_rules_engine.md | kernel/modules/context.py:1318, kernel/modules/protocol.py:467, kernel/rules/engine.py:280 |  |
| `kernel_attach_chunk_by_id_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/dev/events_catalog_scopes.md | kernel/activities/manager.py:2159, kernel/modules/context.py:824, kernel/modules/protocol.py:258 |  |
| `kernel_attach_event_loop_non_atomic` | docs_ru/canon/architecture/kernel/architecture_070_lifecycle.md | kernel/kernel.py:572 |  |
| `kernel_attach_world_channel_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_090_snapshots.md | kernel/channels/manager.py:272 |  |
| `kernel_begin_block_read_atomic` | — | kernel/blocks/manager.py:854 |  |
| `kernel_block_act_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_041_external_acts.md, docs_ru/canon/architecture/modules/architecture_module_process_manager.md, docs_ru/canon/concept/modules/concept_module_process_manager.md | kernel/acts/manager.py:352, kernel/modules/context.py:618, kernel/modules/protocol.py:191 |  |
| `kernel_broadcast_async` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_060_modules.md | kernel/channels/manager.py:436, kernel/modules/context.py:1247, kernel/modules/protocol.py:435 |  |
| `kernel_broadcast_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_interroom.md, docs_ru/canon/concept/kernel/concept_040_kernel.md | kernel/channels/manager.py:399, kernel/modules/context.py:1241, kernel/modules/protocol.py:434 |  |
| `kernel_broadcast_received_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | kernel/channels/manager.py:514 |  |
| `kernel_build_chain_atomic` | docs_ru/canon/architecture/kernel/architecture_043_multimodal.md, docs_ru/canon/architecture/modules/architecture_module_video_audio.md | kernel/modules/context.py:1478, kernel/modules/protocol.py:530, kernel/multimodal/manager.py:395 |  |
| `kernel_call_module_function_async` | docs_ru/canon/architecture/kernel/architecture_060_modules.md | kernel/modules/context.py:455, kernel/modules/manager.py:1811, kernel/modules/protocol.py:116 |  |
| `kernel_call_module_function_atomic` | docs_ru/canon/architecture/kernel/architecture_060_modules.md | kernel/modules/context.py:447, kernel/modules/manager.py:1781, kernel/modules/protocol.py:112 |  |
| `kernel_call_module_function_non_atomic` | docs_ru/canon/architecture/kernel/architecture_060_modules.md | kernel/modules/context.py:451, kernel/modules/manager.py:1799, kernel/modules/protocol.py:114 |  |
| `kernel_cas_add_message_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:1920, kernel/modules/context.py:973, kernel/modules/protocol.py:326 |  |
| `kernel_cas_append_chunk_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:2057, kernel/modules/context.py:1018, kernel/modules/protocol.py:347 |  |
| `kernel_cas_attach_chunk_by_id_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:2165, kernel/modules/context.py:1033, kernel/modules/protocol.py:354 |  |
| `kernel_cas_change_message_meta_atomic` | docs_ru/canon/architecture/kernel/architecture_011_meta.md, docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_090_snapshots.md | kernel/activities/manager.py:2031, kernel/modules/context.py:1039, kernel/modules/protocol.py:357 |  |
| `kernel_cas_concatenate_text_chunks_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:2087, kernel/modules/context.py:1044, kernel/modules/protocol.py:359 |  |
| `kernel_cas_insert_chunk_at_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:2114, kernel/modules/context.py:1023, kernel/modules/protocol.py:350 |  |
| `kernel_cas_insert_message_after_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:1926, kernel/modules/context.py:978, kernel/modules/protocol.py:328 |  |
| `kernel_cas_insert_message_at_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:1932, kernel/modules/context.py:983, kernel/modules/protocol.py:330 |  |
| `kernel_cas_remove_chunk_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:2137, kernel/modules/context.py:1028, kernel/modules/protocol.py:352 |  |
| `kernel_cas_remove_message_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:1963, kernel/modules/context.py:988, kernel/modules/protocol.py:332 |  |
| `kernel_cas_remove_unchanged_message_atomic` | — | kernel/activities/manager.py:1970 |  |
| `kernel_cas_replace_feed_range_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_compress.md | kernel/activities/manager.py:2466, kernel/modules/context.py:993, kernel/modules/protocol.py:334 |  |
| `kernel_cas_replace_message_content_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_basic_tools.md | kernel/activities/manager.py:2233, kernel/modules/context.py:1012, kernel/modules/protocol.py:344 |  |
| `kernel_cas_replace_messages_by_indexes_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:2620, kernel/modules/context.py:1006, kernel/modules/protocol.py:341 |  |
| `kernel_cas_replace_messages_by_meta_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:2571, kernel/modules/context.py:999, kernel/modules/protocol.py:337 |  |
| `kernel_change_activity_meta_atomic` | docs_ru/canon/architecture/kernel/architecture_011_meta.md, docs_ru/dev/events_catalog_scopes.md | kernel/activities/manager.py:389 |  |
| `kernel_change_chunk_meta_atomic` | docs_ru/canon/architecture/kernel/architecture_011_meta.md, docs_ru/dev/events_catalog_scopes.md | kernel/activities/manager.py:401 |  |
| `kernel_change_free_message_meta_atomic` | docs_ru/canon/architecture/kernel/architecture_011_meta.md, docs_ru/dev/events_catalog_scopes.md | kernel/activities/manager.py:395 |  |
| `kernel_change_message_meta_atomic` | docs_ru/canon/architecture/kernel/architecture_011_meta.md, docs_ru/dev/events_catalog_scopes.md | kernel/activities/manager.py:2019, kernel/modules/context.py:829, kernel/modules/protocol.py:260 |  |
| `kernel_change_module_meta_atomic` | docs_ru/canon/architecture/kernel/architecture_011_meta.md, docs_ru/dev/events_catalog_scopes.md | kernel/modules/manager.py:270 |  |
| `kernel_check_activities_exist_long_atomic` | docs_ru/canon/architecture/kernel/architecture_000_overview.md, docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/modules/context.py:1280, kernel/modules/protocol.py:441, kernel/world_lock/manager.py:294 |  |
| `kernel_check_assertion_tree_async` | docs_ru/canon/architecture/kernel/architecture_042_rules_engine.md | kernel/modules/context.py:1322, kernel/modules/protocol.py:469, kernel/rules/engine.py:269 |  |
| `kernel_check_file_access_atomic` | docs_ru/canon/architecture/kernel/architecture_010_message.md, docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md, docs_ru/canon/architecture/kernel/architecture_060_modules.md | kernel/blocks/manager.py:1131, kernel/modules/context.py:750, kernel/modules/protocol.py:235 |  |
| `kernel_check_protected_file_atomic` | docs_ru/canon/architecture/kernel/architecture_060_modules.md | kernel/modules/manager.py:967 |  |
| `kernel_check_stdio_handle_is_captured_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/channels/manager.py:814, kernel/modules/context.py:1288, kernel/modules/protocol.py:445 |  |
| `kernel_clear_world_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | — |  |
| `kernel_clear_world_long_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:1408 |  |
| `kernel_close_all_fs_watchers_of_atomic` | — | kernel/file_watch/manager.py:139 |  |
| `kernel_close_fs_watcher_atomic` | — | kernel/file_watch/manager.py:133 |  |
| `kernel_collect_includes_async` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/kernel.py:672, kernel/modules/context.py:484, kernel/modules/protocol.py:127 |  |
| `kernel_collect_leaked_holds_atomic` | docs_ru/canon/architecture/kernel/architecture_010_message.md | kernel/blocks/manager.py:1284, kernel/modules/context.py:754, kernel/modules/protocol.py:237 |  |
| `kernel_collect_messages_ascending_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_hints.md, docs_ru/canon/architecture/modules/architecture_module_recognizer.md, docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | kernel/activities/manager.py:1830, kernel/modules/context.py:833, kernel/modules/protocol.py:262 |  |
| `kernel_commit_block_temperature_atomic` | docs_ru/canon/architecture/kernel/architecture_010_message.md | kernel/blocks/manager.py:668 |  |
| `kernel_compare_exchange_message_content_and_meta_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/dev/events_catalog_scopes.md | kernel/activities/manager.py:2269, kernel/modules/context.py:1087, kernel/modules/protocol.py:378 |  |
| `kernel_compare_exchange_message_content_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/dev/events_catalog_scopes.md | kernel/activities/manager.py:2259, kernel/modules/context.py:1081, kernel/modules/protocol.py:377 |  |
| `kernel_concatenate_text_chunks_atomic` | docs_ru/canon/architecture/kernel/architecture_010_message.md, docs_ru/dev/events_catalog_scopes.md | kernel/activities/manager.py:2080, kernel/modules/context.py:820, kernel/modules/protocol.py:256 |  |
| `kernel_config_async` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/dev/events_catalog_scopes.md | kernel/config.py:97 |  |
| `kernel_config_pending_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_gui.md | kernel/config.py:254, kernel/modules/context.py:480, kernel/modules/protocol.py:125 |  |
| `kernel_configure_room_root_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:1100 |  |
| `kernel_copy_chunk_atomic` | docs_ru/canon/architecture/kernel/architecture_010_message.md, docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_documents.md, docs_ru/canon/architecture/modules/architecture_module_files.md, docs_ru/canon/architecture/modules/architecture_module_images.md, docs_ru/canon/architecture/modules/architecture_module_video_audio.md | kernel/activities/manager.py:559, kernel/modules/context.py:1105, kernel/modules/protocol.py:381 |  |
| `kernel_create_agent_activity_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/dev/events_catalog_scopes.md | kernel/activities/manager.py:830, kernel/modules/context.py:837, kernel/modules/protocol.py:264 |  |
| `kernel_create_agent_room_atomic` | docs_ru/canon/architecture/kernel/architecture_020_activity.md, docs_ru/canon/architecture/kernel/architecture_030_room.md, docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_070_lifecycle.md, docs_ru/canon/architecture/modules/architecture_module_bootstrap.md, docs_ru/canon/architecture/modules/architecture_module_inference_effectors.md | kernel/activities/manager.py:1092, kernel/modules/context.py:841, kernel/modules/protocol.py:266 |  |
| `kernel_create_base_decoder_non_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/kernel.py:803, kernel/modules/context.py:516, kernel/modules/protocol.py:143 |  |
| `kernel_create_base_encoder_non_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/kernel.py:799, kernel/modules/context.py:512, kernel/modules/protocol.py:141 |  |
| `kernel_create_binary_chunk_from_bytes_atomic` | docs_ru/canon/architecture/kernel/architecture_010_message.md | kernel/activities/manager.py:586, kernel/modules/context.py:845, kernel/modules/protocol.py:268 |  |
| `kernel_create_binary_chunk_from_file_async` | docs_ru/canon/architecture/kernel/architecture_010_message.md, docs_ru/canon/architecture/modules/architecture_module_files.md | kernel/activities/manager.py:591, kernel/modules/context.py:849, kernel/modules/protocol.py:270 |  |
| `kernel_create_binary_chunk_from_held_file_async` | docs_ru/canon/architecture/kernel/architecture_010_message.md | kernel/activities/manager.py:607 |  |
| `kernel_create_binary_chunk_from_remote_async` | docs_ru/canon/architecture/kernel/architecture_010_message.md | kernel/activities/manager.py:617 |  |
| `kernel_create_block_from_bytes_atomic` | docs_ru/canon/architecture/kernel/architecture_010_message.md | kernel/blocks/manager.py:288 |  |
| `kernel_create_block_from_file_async` | docs_ru/canon/architecture/kernel/architecture_010_message.md | kernel/blocks/manager.py:352 |  |
| `kernel_create_block_from_remote_async` | docs_ru/canon/architecture/kernel/architecture_010_message.md | kernel/blocks/manager.py:461 |  |
| `kernel_create_capture_context_atomic` | docs_ru/canon/architecture/kernel/architecture_090_snapshots.md, docs_ru/canon/architecture/modules/architecture_module_recorder.md, docs_ru/dev/events_catalog_scopes.md | kernel/modules/context.py:363, kernel/modules/protocol.py:76, kernel/snapshots/manager.py:304 |  |
| `kernel_create_feed_projection_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_070_lifecycle.md, docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | kernel/channels/manager.py:839, kernel/modules/context.py:1300, kernel/modules/protocol.py:449 |  |
| `kernel_create_fs_watcher_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md, docs_ru/canon/concept/modules/concept_module_files.md | kernel/file_watch/manager.py:109, kernel/modules/context.py:1223, kernel/modules/protocol.py:432 |  |
| `kernel_create_launched_room_atomic` | docs_ru/canon/architecture/kernel/architecture_030_room.md, docs_ru/canon/architecture/kernel/architecture_070_lifecycle.md, docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | kernel/activities/manager.py:1048, kernel/modules/context.py:853, kernel/modules/protocol.py:457 |  |
| `kernel_create_room_async` | docs_ru/canon/architecture/kernel/architecture_030_room.md | — |  |
| `kernel_create_room_from_snapshot_long_atomic` | docs_ru/canon/architecture/kernel/architecture_000_overview.md, docs_ru/canon/architecture/kernel/architecture_090_snapshots.md, docs_ru/dev/events_catalog_scopes.md | kernel/modules/context.py:398, kernel/modules/protocol.py:89, kernel/snapshots/manager.py:691 |  |
| `kernel_create_stopwatch_atomic` | docs_ru/canon/architecture/kernel/architecture_060_modules.md, docs_ru/canon/architecture/modules/architecture_module_basic_tools.md, docs_ru/canon/architecture/modules/architecture_module_hardware.md, docs_ru/canon/architecture/modules/architecture_module_inference_effectors.md | kernel/clock/manager.py:207, kernel/modules/context.py:1216, kernel/modules/protocol.py:429 |  |
| `kernel_create_tool_activity_atomic` | docs_ru/canon/architecture/kernel/architecture_020_activity.md, docs_ru/canon/architecture/kernel/architecture_030_room.md, docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md, docs_ru/canon/architecture/modules/architecture_module_graphs.md, docs_ru/canon/architecture/modules/architecture_module_recognizer.md, docs_ru/dev/events_catalog_scopes.md | kernel/activities/manager.py:855, kernel/modules/context.py:857, kernel/modules/protocol.py:272 |  |
| `kernel_create_tool_room_atomic` | docs_ru/canon/architecture/kernel/architecture_020_activity.md, docs_ru/canon/architecture/kernel/architecture_030_room.md, docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_070_lifecycle.md, docs_ru/canon/architecture/modules/architecture_module_bootstrap.md, docs_ru/canon/architecture/modules/architecture_module_graphs.md | kernel/activities/manager.py:1084, kernel/modules/context.py:861, kernel/modules/protocol.py:274 |  |
| `kernel_decide_temperature_atomic` | docs_ru/canon/architecture/kernel/architecture_010_message.md | kernel/blocks/manager.py:630 |  |
| `kernel_decode_base_non_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/kernel.py:794, kernel/modules/context.py:508, kernel/modules/protocol.py:139 |  |
| `kernel_delete_act_atomic` | docs_ru/canon/architecture/kernel/architecture_041_external_acts.md | kernel/acts/manager.py:312, kernel/modules/context.py:639, kernel/modules/protocol.py:197 |  |
| `kernel_delete_activity_async` | docs_ru/canon/architecture/kernel/architecture_020_activity.md, docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_bootstrap.md, docs_ru/canon/architecture/modules/architecture_module_gui.md, docs_ru/canon/architecture/modules/architecture_module_idle_guard.md, docs_ru/canon/architecture/modules/architecture_module_inference.md, docs_ru/canon/architecture/modules/architecture_module_inference_effectors.md, docs_ru/canon/architecture/modules/architecture_module_loop_guard.md | kernel/activities/manager.py:1544, kernel/modules/context.py:865, kernel/modules/protocol.py:276 |  |
| `kernel_delete_activity_atomic` | docs_ru/canon/architecture/kernel/architecture_020_activity.md, docs_ru/canon/architecture/kernel/architecture_030_room.md, docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_budget_control.md, docs_ru/canon/architecture/modules/architecture_module_clipboard.md | kernel/activities/manager.py:1516, kernel/modules/context.py:869, kernel/modules/protocol.py:278 |  |
| `kernel_delete_all_acts_of_atomic` | — | kernel/acts/manager.py:331 |  |
| `kernel_delete_all_assertions_of_atomic` | docs_ru/canon/architecture/kernel/architecture_042_rules_engine.md | kernel/rules/engine.py:231 |  |
| `kernel_delete_all_effectors_of_atomic` | docs_ru/canon/architecture/kernel/architecture_043_multimodal.md | kernel/multimodal/manager.py:351 |  |
| `kernel_delete_all_tools_of_atomic` | — | kernel/tools/manager.py:647 |  |
| `kernel_delete_assertion_atomic` | docs_ru/canon/architecture/kernel/architecture_042_rules_engine.md, docs_ru/dev/events_catalog_scopes.md | kernel/modules/context.py:1326, kernel/modules/protocol.py:471, kernel/rules/engine.py:216 |  |
| `kernel_delete_effector_async` | docs_ru/canon/architecture/kernel/architecture_043_multimodal.md, docs_ru/canon/architecture/modules/architecture_module_inference_effectors.md | kernel/modules/context.py:1482, kernel/modules/protocol.py:532, kernel/multimodal/manager.py:296 |  |
| `kernel_delete_effector_atomic` | docs_ru/canon/architecture/kernel/architecture_043_multimodal.md, docs_ru/canon/architecture/modules/architecture_module_graphics3d.md, docs_ru/canon/architecture/modules/architecture_module_video_audio.md | kernel/modules/context.py:1488, kernel/modules/protocol.py:534, kernel/multimodal/manager.py:247 |  |
| `kernel_delete_event_kind_atomic` | docs_ru/canon/architecture/kernel/architecture_050_events.md, docs_ru/canon/architecture/kernel/architecture_060_modules.md | kernel/events/manager.py:178, kernel/modules/context.py:728, kernel/modules/protocol.py:229 |  |
| `kernel_delete_event_kinds_of_atomic` | — | kernel/events/manager.py:192 |  |
| `kernel_delete_protected_setting_async` | — | kernel/modules/context.py:316, kernel/modules/manager.py:1067, kernel/modules/protocol.py:49 |  |
| `kernel_delete_protected_setting_non_atomic` | docs_ru/canon/architecture/kernel/architecture_060_modules.md | kernel/modules/context.py:300, kernel/modules/manager.py:1039, kernel/modules/protocol.py:41 |  |
| `kernel_delete_room_contents_atomic` | docs_ru/canon/architecture/kernel/architecture_030_room.md | kernel/activities/manager.py:1634 |  |
| `kernel_delete_room_contents_long_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | — |  |
| `kernel_delete_room_if_exists_long_atomic` | — | kernel/activities/manager.py:1613 |  |
| `kernel_delete_room_long_atomic` | docs_ru/canon/architecture/kernel/architecture_000_overview.md, docs_ru/canon/architecture/kernel/architecture_020_activity.md, docs_ru/canon/architecture/kernel/architecture_030_room.md, docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_050_events.md, docs_ru/canon/architecture/kernel/architecture_060_modules.md, docs_ru/canon/architecture/kernel/architecture_070_lifecycle.md, docs_ru/canon/architecture/modules/architecture_module_bootstrap.md, docs_ru/canon/architecture/modules/architecture_module_compress.md, docs_ru/canon/architecture/modules/architecture_module_inference.md, docs_ru/canon/concept/modules/concept_module_forwarding.md, docs_ru/dev/events_catalog_scopes.md | kernel/activities/manager.py:1607, kernel/modules/context.py:873, kernel/modules/protocol.py:280 |  |
| `kernel_delete_tool_async` | docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md, docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md, docs_ru/dev/events_catalog_scopes.md | kernel/modules/context.py:1358, kernel/modules/protocol.py:483, kernel/tools/manager.py:545 |  |
| `kernel_delete_tool_atomic` | docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md, docs_ru/canon/architecture/modules/architecture_module_basic_tools.md, docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | kernel/modules/context.py:1364, kernel/modules/protocol.py:485, kernel/tools/manager.py:512 |  |
| `kernel_deserialize_first_non_atomic` | — | kernel/serialization/reader.py:303 |  |
| `kernel_deserialize_non_atomic` | docs_ru/canon/architecture/kernel/architecture_078_binary_serialization.md | kernel/serialization/reader.py:295 |  |
| `kernel_deserialize_stream_non_atomic` | docs_ru/canon/architecture/kernel/architecture_078_binary_serialization.md | kernel/serialization/reader.py:352 |  |
| `kernel_deserialize_value_non_atomic` | docs_ru/canon/architecture/kernel/architecture_078_binary_serialization.md | kernel/serialization/reader.py:315 |  |
| `kernel_detach_block_file_atomic` | docs_ru/canon/architecture/kernel/architecture_010_message.md | kernel/blocks/manager.py:1219 |  |
| `kernel_detach_world_channel_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/channels/manager.py:298 |  |
| `kernel_detect_content_type_or_ambiguity_async` | docs_ru/canon/architecture/kernel/architecture_043_multimodal.md, docs_ru/canon/architecture/modules/architecture_module_documents.md, docs_ru/canon/architecture/modules/architecture_module_files.md | kernel/modules/context.py:1502, kernel/modules/protocol.py:540, kernel/multimodal/manager.py:446 |  |
| `kernel_detect_content_type_or_ambiguity_non_atomic` | docs_ru/canon/architecture/kernel/architecture_043_multimodal.md | kernel/modules/context.py:1498, kernel/modules/protocol.py:538, kernel/multimodal/manager.py:441 |  |
| `kernel_detect_text_encoding_non_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_files.md, docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | kernel/kernel.py:757, kernel/modules/context.py:488, kernel/modules/protocol.py:129 |  |
| `kernel_discard_effector_atomic` | docs_ru/canon/architecture/kernel/architecture_043_multimodal.md | kernel/multimodal/manager.py:342 |  |
| `kernel_discard_tool_atomic` | — | kernel/tools/manager.py:637 |  |
| `kernel_drop_quarantine_atomic` | — | kernel/acts/manager.py:506 |  |
| `kernel_dump_strict_yaml_non_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/kernel.py:721, kernel/modules/context.py:540, kernel/modules/protocol.py:155 |  |
| `kernel_dump_yaml_document_non_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/kernel.py:753, kernel/modules/context.py:559, kernel/modules/protocol.py:164 |  |
| `kernel_dump_yaml_non_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md | kernel/kernel.py:740, kernel/modules/context.py:549, kernel/modules/protocol.py:159 |  |
| `kernel_edit_distance_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_files.md | kernel/kernel.py:702, kernel/modules/context.py:528, kernel/modules/protocol.py:149 |  |
| `kernel_effector_exists_atomic` | docs_ru/canon/architecture/kernel/architecture_043_multimodal.md | kernel/modules/context.py:1494, kernel/modules/protocol.py:536, kernel/multimodal/manager.py:364 |  |
| `kernel_emit_atomic` | docs_ru/canon/architecture/kernel/architecture_000_overview.md, docs_ru/canon/architecture/kernel/architecture_041_external_acts.md, docs_ru/canon/architecture/kernel/architecture_050_events.md | kernel/events/manager.py:342, kernel/modules/context.py:693, kernel/modules/protocol.py:213 |  |
| `kernel_emit_lazy_atomic` | docs_ru/canon/architecture/kernel/architecture_000_overview.md, docs_ru/canon/architecture/kernel/architecture_050_events.md | kernel/events/manager.py:350, kernel/modules/context.py:697, kernel/modules/protocol.py:215 |  |
| `kernel_emit_lazy_non_atomic` | docs_ru/canon/architecture/kernel/architecture_000_overview.md, docs_ru/canon/architecture/kernel/architecture_050_events.md | kernel/events/manager.py:362, kernel/modules/context.py:701, kernel/modules/protocol.py:217 |  |
| `kernel_emit_non_atomic` | docs_ru/canon/architecture/kernel/architecture_000_overview.md, docs_ru/canon/architecture/kernel/architecture_041_external_acts.md, docs_ru/canon/architecture/kernel/architecture_050_events.md | kernel/events/manager.py:356, kernel/modules/context.py:705, kernel/modules/protocol.py:219 |  |
| `kernel_encode_base_non_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/kernel.py:789, kernel/modules/context.py:504, kernel/modules/protocol.py:137 |  |
| `kernel_event_kind_exists_atomic` | docs_ru/canon/architecture/kernel/architecture_050_events.md | kernel/events/manager.py:208, kernel/modules/context.py:709, kernel/modules/protocol.py:221 |  |
| `kernel_exchange_message_content_and_meta_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/dev/events_catalog_scopes.md | kernel/activities/manager.py:2285, kernel/modules/context.py:1100, kernel/modules/protocol.py:380 |  |
| `kernel_exchange_message_content_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/dev/events_catalog_scopes.md | kernel/activities/manager.py:2279, kernel/modules/context.py:1095, kernel/modules/protocol.py:379 |  |
| `kernel_expand_includes_async` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_roles.md | kernel/kernel.py:677, kernel/modules/context.py:563, kernel/modules/protocol.py:166 |  |
| `kernel_expand_includes_non_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/kernel.py:681, kernel/modules/context.py:567, kernel/modules/protocol.py:168 |  |
| `kernel_fence_markdown_non_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | kernel/kernel.py:639, kernel/modules/context.py:603, kernel/modules/protocol.py:185 |  |
| `kernel_find_activity_anywhere_long_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | — |  |
| `kernel_find_activity_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:652, kernel/modules/context.py:877, kernel/modules/protocol.py:282 |  |
| `kernel_find_acts_atomic` | docs_ru/canon/architecture/kernel/architecture_041_external_acts.md | kernel/acts/manager.py:411, kernel/modules/context.py:645, kernel/modules/protocol.py:199 |  |
| `kernel_find_chunk_anywhere_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | — |  |
| `kernel_find_chunk_anywhere_long_atomic` | — | kernel/activities/manager.py:1394 |  |
| `kernel_find_current_tool_atomic` | docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md | kernel/modules/context.py:1370, kernel/modules/protocol.py:487, kernel/tools/manager.py:733 |  |
| `kernel_find_effectors_atomic` | docs_ru/canon/architecture/kernel/architecture_043_multimodal.md | kernel/modules/context.py:1506, kernel/modules/protocol.py:542, kernel/multimodal/manager.py:368 |  |
| `kernel_find_in_lineage_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:1775, kernel/modules/context.py:881, kernel/modules/protocol.py:284 |  |
| `kernel_find_live_emitter_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_forwarding.md | kernel/activities/manager.py:712, kernel/modules/context.py:885, kernel/modules/protocol.py:286 |  |
| `kernel_find_message_anywhere_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | — |  |
| `kernel_find_message_anywhere_long_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:1380 |  |
| `kernel_find_message_ascending_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_basic_tools.md, docs_ru/canon/architecture/modules/architecture_module_forwarding.md, docs_ru/canon/architecture/modules/architecture_module_hints.md, docs_ru/canon/architecture/modules/architecture_module_inference.md, docs_ru/canon/architecture/modules/architecture_module_recognizer.md | kernel/activities/manager.py:1824, kernel/modules/context.py:901, kernel/modules/protocol.py:292 |  |
| `kernel_find_messages_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:1756, kernel/modules/context.py:905, kernel/modules/protocol.py:294 |  |
| `kernel_find_messages_iterative_non_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:1833, kernel/modules/context.py:909, kernel/modules/protocol.py:296 |  |
| `kernel_find_repetition_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/kernel.py:616, kernel/modules/context.py:571, kernel/modules/protocol.py:170 |  |
| `kernel_find_route_non_atomic` | docs_ru/canon/architecture/kernel/architecture_043_multimodal.md | kernel/modules/context.py:1510, kernel/modules/protocol.py:544, kernel/multimodal/manager.py:407 |  |
| `kernel_find_structure_kind_non_atomic` | docs_ru/canon/architecture/kernel/architecture_078_binary_serialization.md | kernel/serialization/structural/registry.py:165 |  |
| `kernel_find_tool_atomic` | docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md, docs_ru/canon/architecture/modules/architecture_module_recognizer.md | kernel/modules/context.py:1374, kernel/modules/protocol.py:489, kernel/tools/manager.py:666 |  |
| `kernel_find_tools_atomic` | docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md, docs_ru/canon/architecture/modules/architecture_module_recognizer.md | kernel/modules/context.py:1378, kernel/modules/protocol.py:491, kernel/tools/manager.py:690 |  |
| `kernel_find_top_room_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_autocompress.md, docs_ru/canon/architecture/modules/architecture_module_basic_tools.md | kernel/activities/manager.py:723, kernel/modules/context.py:913, kernel/modules/protocol.py:298 |  |
| `kernel_finish_activity_atomic` | docs_ru/canon/architecture/kernel/architecture_020_activity.md, docs_ru/canon/architecture/kernel/architecture_030_room.md, docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:1527 |  |
| `kernel_format_tool_call_non_atomic` | docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md | — |  |
| `kernel_generate_tool_call_text_atomic` | docs_ru/canon/architecture/kernel/architecture_000_overview.md, docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md, docs_ru/canon/architecture/modules/architecture_module_basic_tools.md, docs_ru/canon/architecture/modules/architecture_module_clipboard.md, docs_ru/canon/architecture/modules/architecture_module_mcp_server.md, docs_ru/canon/architecture/modules/architecture_module_recognizer.md, docs_ru/canon/architecture/modules/architecture_module_universal_access.md, docs_ru/canon/concept/modules/concept_module_recognizer.md | kernel/kernel.py:686, kernel/modules/context.py:520, kernel/modules/protocol.py:145 |  |
| `kernel_generate_variant_text_non_atomic` | docs_ru/canon/architecture/modules/architecture_module_budget_control.md, docs_ru/canon/architecture/modules/architecture_module_forwarding.md, docs_ru/canon/architecture/modules/architecture_module_recognizer.md, docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md | — |  |
| `kernel_get_act_atomic` | docs_ru/canon/architecture/kernel/architecture_041_external_acts.md | kernel/acts/manager.py:429, kernel/modules/context.py:649, kernel/modules/protocol.py:201 |  |
| `kernel_get_act_blockers_atomic` | docs_ru/canon/architecture/kernel/architecture_041_external_acts.md | kernel/acts/manager.py:385, kernel/modules/context.py:631, kernel/modules/protocol.py:195 |  |
| `kernel_get_action_context_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_hints.md | kernel/kernel.py:606, kernel/modules/context.py:575, kernel/modules/protocol.py:172 |  |
| `kernel_get_activities_of_tool_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:705, kernel/modules/context.py:917, kernel/modules/protocol.py:300 |  |
| `kernel_get_activity_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:661, kernel/modules/context.py:921, kernel/modules/protocol.py:302 |  |
| `kernel_get_activity_info_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_basic_tools.md, docs_ru/canon/architecture/modules/architecture_module_gui.md, docs_ru/canon/architecture/modules/architecture_module_hints.md | kernel/activities/manager.py:666, kernel/modules/context.py:925, kernel/modules/protocol.py:304 |  |
| `kernel_get_activity_meta_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:674, kernel/modules/context.py:929, kernel/modules/protocol.py:306 |  |
| `kernel_get_acts_atomic` | docs_ru/canon/architecture/kernel/architecture_041_external_acts.md | kernel/acts/manager.py:436, kernel/modules/context.py:653, kernel/modules/protocol.py:203 |  |
| `kernel_get_all_activities_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:1374 |  |
| `kernel_get_all_activities_long_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | — |  |
| `kernel_get_assertions_atomic` | docs_ru/canon/architecture/kernel/architecture_042_rules_engine.md | kernel/modules/context.py:1336, kernel/modules/protocol.py:473, kernel/rules/engine.py:246 |  |
| `kernel_get_block_body_location_atomic` | docs_ru/canon/architecture/kernel/architecture_010_message.md | kernel/blocks/manager.py:1196 |  |
| `kernel_get_boot_record_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/kernel.py:817, kernel/modules/context.py:470, kernel/modules/protocol.py:122 |  |
| `kernel_get_child_activities_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_autocompress.md, docs_ru/canon/architecture/modules/architecture_module_basic_tools.md, docs_ru/canon/architecture/modules/architecture_module_budget_control.md | kernel/activities/manager.py:679, kernel/modules/context.py:939, kernel/modules/protocol.py:308 |  |
| `kernel_get_chunk_tokens_non_atomic` | docs_ru/canon/architecture/kernel/architecture_043_multimodal.md, docs_ru/canon/architecture/modules/architecture_module_compress.md | kernel/modules/context.py:1514, kernel/modules/protocol.py:546, kernel/multimodal/manager.py:417 |  |
| `kernel_get_chunks_tokens_non_atomic` | docs_ru/canon/architecture/kernel/architecture_043_multimodal.md | kernel/modules/context.py:1518, kernel/modules/protocol.py:548, kernel/multimodal/manager.py:421 |  |
| `kernel_get_coarse_time_atomic` | docs_ru/canon/architecture/kernel/architecture_060_modules.md | kernel/clock/manager.py:201, kernel/modules/context.py:1209, kernel/modules/protocol.py:428 |  |
| `kernel_get_current_activity_atomic` | docs_ru/canon/architecture/kernel/architecture_020_activity.md, docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md, docs_ru/canon/concept/kernel/concept_044_kernel_tools.md | kernel/modules/context.py:1386, kernel/modules/protocol.py:496, kernel/tools/manager.py:747 |  |
| `kernel_get_descendants_atomic` | docs_ru/canon/architecture/kernel/architecture_060_modules.md, docs_ru/canon/architecture/modules/architecture_module_basic_tools.md, docs_ru/canon/architecture/modules/architecture_module_files.md | kernel/activities/manager.py:686, kernel/modules/context.py:933, kernel/modules/protocol.py:310 |  |
| `kernel_get_effector_atomic` | — | kernel/modules/context.py:1526, kernel/modules/protocol.py:552, kernel/multimodal/manager.py:388 |  |
| `kernel_get_effectors_atomic` | docs_ru/canon/architecture/kernel/architecture_043_multimodal.md | kernel/modules/context.py:1522, kernel/modules/protocol.py:550, kernel/multimodal/manager.py:384 |  |
| `kernel_get_emitter_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_hints.md | kernel/activities/manager.py:670, kernel/modules/context.py:943, kernel/modules/protocol.py:312 |  |
| `kernel_get_error_counters_atomic` | docs_ru/canon/architecture/kernel/architecture_080_errors.md | kernel/errors/manager.py:100, kernel/modules/context.py:239, kernel/modules/protocol.py:31 |  |
| `kernel_get_event_kinds_atomic` | docs_ru/canon/architecture/kernel/architecture_050_events.md | kernel/events/manager.py:212, kernel/modules/context.py:713, kernel/modules/protocol.py:223 |  |
| `kernel_get_execution_lifetime_atomic` | — | kernel/modules/context.py:1382, kernel/modules/protocol.py:494, kernel/tools/manager.py:739 |  |
| `kernel_get_feed_generation_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_autocompress.md | kernel/activities/manager.py:738, kernel/modules/context.py:963, kernel/modules/protocol.py:322 |  |
| `kernel_get_feed_generations_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_autocompress.md, docs_ru/canon/architecture/modules/architecture_module_compress.md | kernel/activities/manager.py:1723, kernel/modules/context.py:947, kernel/modules/protocol.py:314 |  |
| `kernel_get_feed_length_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_hints.md | kernel/activities/manager.py:1682, kernel/modules/context.py:951, kernel/modules/protocol.py:316 |  |
| `kernel_get_feed_messages_non_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:1726, kernel/modules/context.py:955, kernel/modules/protocol.py:318 |  |
| `kernel_get_feed_snapshot_non_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_compress.md, docs_ru/canon/architecture/modules/architecture_module_inference.md | kernel/activities/manager.py:1741, kernel/modules/context.py:959, kernel/modules/protocol.py:320 |  |
| `kernel_get_feed_state_atomic` | — | kernel/activities/manager.py:1712 |  |
| `kernel_get_group_info_atomic` | docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md | kernel/modules/context.py:1390, kernel/modules/protocol.py:498, kernel/tools/manager.py:722 |  |
| `kernel_get_launch_configuration_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | kernel/kernel.py:823, kernel/modules/context.py:474, kernel/modules/protocol.py:123 |  |
| `kernel_get_main_room_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_070_lifecycle.md, docs_ru/canon/architecture/modules/architecture_module_bootstrap.md, docs_ru/canon/architecture/modules/architecture_module_inference_effectors.md | kernel/activities/manager.py:1454, kernel/modules/context.py:773, kernel/modules/protocol.py:451 |  |
| `kernel_get_message_at_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:1690, kernel/modules/context.py:1049, kernel/modules/protocol.py:361 |  |
| `kernel_get_message_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_inference_effectors.md | kernel/activities/manager.py:1686, kernel/modules/context.py:1053, kernel/modules/protocol.py:363 |  |
| `kernel_get_message_generation_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:744, kernel/modules/context.py:967, kernel/modules/protocol.py:324 |  |
| `kernel_get_message_tokens_non_atomic` | docs_ru/canon/architecture/kernel/architecture_043_multimodal.md | kernel/modules/context.py:1530, kernel/modules/protocol.py:554, kernel/multimodal/manager.py:425 |  |
| `kernel_get_messages_tokens_non_atomic` | docs_ru/canon/architecture/kernel/architecture_043_multimodal.md | kernel/modules/context.py:1534, kernel/modules/protocol.py:556, kernel/multimodal/manager.py:428 |  |
| `kernel_get_module_hashes_atomic` | docs_ru/canon/architecture/kernel/architecture_060_modules.md | kernel/modules/context.py:419, kernel/modules/manager.py:1102, kernel/modules/protocol.py:98 |  |
| `kernel_get_module_info_atomic` | docs_ru/canon/architecture/kernel/architecture_060_modules.md | kernel/modules/context.py:431, kernel/modules/manager.py:1091, kernel/modules/protocol.py:104 |  |
| `kernel_get_module_meta_atomic` | docs_ru/canon/architecture/kernel/architecture_060_modules.md | kernel/modules/context.py:439, kernel/modules/manager.py:1113, kernel/modules/protocol.py:108 |  |
| `kernel_get_module_names_atomic` | docs_ru/canon/architecture/kernel/architecture_060_modules.md | kernel/modules/context.py:423, kernel/modules/manager.py:956, kernel/modules/protocol.py:100 |  |
| `kernel_get_module_public_functions_atomic` | docs_ru/canon/architecture/kernel/architecture_060_modules.md | kernel/modules/context.py:443, kernel/modules/manager.py:1710, kernel/modules/protocol.py:110 |  |
| `kernel_get_module_settings_atomic` | docs_ru/canon/architecture/kernel/architecture_060_modules.md, docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | kernel/modules/context.py:251, kernel/modules/manager.py:1120, kernel/modules/protocol.py:33 |  |
| `kernel_get_modules_atomic` | docs_ru/canon/architecture/kernel/architecture_060_modules.md | kernel/modules/context.py:435, kernel/modules/manager.py:1095, kernel/modules/protocol.py:106 |  |
| `kernel_get_or_register_act_atomic` | docs_ru/canon/architecture/kernel/architecture_041_external_acts.md | kernel/acts/manager.py:302, kernel/modules/context.py:658, kernel/modules/protocol.py:205 |  |
| `kernel_get_protected_setting_async` | — | kernel/modules/context.py:308, kernel/modules/manager.py:1052, kernel/modules/protocol.py:45 |  |
| `kernel_get_protected_setting_non_atomic` | docs_ru/canon/architecture/kernel/architecture_060_modules.md | kernel/modules/context.py:291, kernel/modules/manager.py:1028, kernel/modules/protocol.py:37 |  |
| `kernel_get_rules_history_settings_atomic` | — | kernel/modules/context.py:1332, kernel/modules/protocol.py:475, kernel/rules/engine.py:251 |  |
| `kernel_get_running_tools_atomic` | docs_ru/canon/architecture/kernel/architecture_020_activity.md, docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md | kernel/modules/context.py:1394, kernel/modules/protocol.py:500, kernel/tools/manager.py:763 |  |
| `kernel_get_settings_dir_atomic` | docs_ru/canon/architecture/kernel/architecture_060_modules.md | kernel/modules/context.py:284, kernel/modules/manager.py:1177, kernel/modules/protocol.py:67 |  |
| `kernel_get_settings_secret_async` | docs_ru/canon/architecture/kernel/architecture_060_modules.md | kernel/modules/context.py:334, kernel/modules/manager.py:1589, kernel/modules/protocol.py:57 |  |
| `kernel_get_settings_secret_non_atomic` | docs_ru/canon/architecture/kernel/architecture_060_modules.md | kernel/modules/context.py:329, kernel/modules/manager.py:1585, kernel/modules/protocol.py:55 |  |
| `kernel_get_subscriptions_atomic` | docs_ru/canon/architecture/kernel/architecture_050_events.md | kernel/events/manager.py:335, kernel/modules/context.py:717, kernel/modules/protocol.py:225 |  |
| `kernel_get_swap_state_atomic` | docs_ru/canon/architecture/kernel/architecture_010_message.md | kernel/blocks/manager.py:1566, kernel/modules/context.py:758, kernel/modules/protocol.py:239 |  |
| `kernel_get_template_data_names_non_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/kernel.py:659, kernel/modules/context.py:583, kernel/modules/protocol.py:175 |  |
| `kernel_get_template_lod_branch_counts_non_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/kernel.py:666, kernel/modules/context.py:587, kernel/modules/protocol.py:177 |  |
| `kernel_get_tool_info_atomic` | docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md, docs_ru/canon/architecture/modules/architecture_module_gui.md | kernel/modules/context.py:1402, kernel/modules/protocol.py:504, kernel/tools/manager.py:715 |  |
| `kernel_get_tools_atomic` | docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md | kernel/modules/context.py:1427, kernel/modules/protocol.py:512, kernel/tools/manager.py:678 |  |
| `kernel_get_tools_in_group_atomic` | docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md | kernel/modules/context.py:1431, kernel/modules/protocol.py:514, kernel/tools/manager.py:684 |  |
| `kernel_get_version_atomic` | — | kernel/kernel.py:812, kernel/modules/context.py:466, kernel/modules/protocol.py:120 |  |
| `kernel_global_add_atomic` | — | kernel/globals/manager.py:514, kernel/modules/context.py:1136, kernel/modules/protocol.py:393 |  |
| `kernel_global_compare_exchange_atomic` | — | kernel/globals/manager.py:522, kernel/modules/context.py:1140, kernel/modules/protocol.py:395 |  |
| `kernel_global_decrement_atomic` | — | kernel/globals/manager.py:510, kernel/modules/context.py:1144, kernel/modules/protocol.py:397 |  |
| `kernel_global_delete_atomic` | — | kernel/globals/manager.py:494, kernel/modules/context.py:1148, kernel/modules/protocol.py:399 |  |
| `kernel_global_exchange_atomic` | — | kernel/globals/manager.py:518, kernel/modules/context.py:1152, kernel/modules/protocol.py:401 |  |
| `kernel_global_exists_atomic` | — | kernel/globals/manager.py:490, kernel/modules/context.py:1156, kernel/modules/protocol.py:403 |  |
| `kernel_global_get_atomic` | — | kernel/globals/manager.py:478, kernel/modules/context.py:1160, kernel/modules/protocol.py:405 |  |
| `kernel_global_get_keys_atomic` | — | kernel/globals/manager.py:498, kernel/modules/context.py:1164, kernel/modules/protocol.py:407 |  |
| `kernel_global_get_pairs_atomic` | — | kernel/globals/manager.py:502, kernel/modules/context.py:1168, kernel/modules/protocol.py:409 |  |
| `kernel_global_increment_atomic` | — | kernel/globals/manager.py:506, kernel/modules/context.py:1172, kernel/modules/protocol.py:411 |  |
| `kernel_global_read_batch_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/globals/manager.py:526, kernel/modules/context.py:1176, kernel/modules/protocol.py:413 |  |
| `kernel_global_set_atomic` | — | kernel/globals/manager.py:486, kernel/modules/context.py:1180, kernel/modules/protocol.py:415 |  |
| `kernel_global_try_get_atomic` | — | kernel/globals/manager.py:482, kernel/modules/context.py:1184, kernel/modules/protocol.py:417 |  |
| `kernel_handle_loop_exception_non_atomic` | — | kernel/errors/manager.py:171 |  |
| `kernel_handle_uncaught_exception_non_atomic` | — | kernel/errors/manager.py:164 |  |
| `kernel_has_stdio_handle_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/channels/manager.py:809, kernel/modules/context.py:1284, kernel/modules/protocol.py:443 |  |
| `kernel_hold_block_file_atomic` | docs_ru/canon/architecture/kernel/architecture_010_message.md | kernel/blocks/manager.py:1260 |  |
| `kernel_hold_run_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_060_modules.md, docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | kernel/activities/manager.py:1473, kernel/modules/context.py:778, kernel/modules/protocol.py:453 |  |
| `kernel_hold_swap_files_atomic` | docs_ru/canon/architecture/kernel/architecture_010_message.md | — |  |
| `kernel_index_block_file_atomic` | docs_ru/canon/architecture/kernel/architecture_010_message.md | kernel/blocks/manager.py:573 |  |
| `kernel_insert_chunk_at_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/dev/events_catalog_scopes.md | kernel/activities/manager.py:2109, kernel/modules/context.py:1057, kernel/modules/protocol.py:365 |  |
| `kernel_insert_message_after_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_hints.md, docs_ru/canon/architecture/modules/architecture_module_inference.md, docs_ru/canon/concept/kernel/concept_020_activity.md, docs_ru/canon/concept/kernel/concept_110_emergent_mechanics.md | kernel/activities/manager.py:1912, kernel/modules/context.py:1061, kernel/modules/protocol.py:367 |  |
| `kernel_insert_message_at_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:1916, kernel/modules/context.py:1065, kernel/modules/protocol.py:369 |  |
| `kernel_is_absolute_path_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/kernel.py:632, kernel/modules/context.py:599, kernel/modules/protocol.py:183 |  |
| `kernel_is_file_used_by_block_atomic` | docs_ru/canon/architecture/kernel/architecture_010_message.md | kernel/blocks/manager.py:1126, kernel/modules/context.py:762, kernel/modules/protocol.py:241 |  |
| `kernel_is_snapshot_loading_atomic` | docs_ru/canon/architecture/kernel/architecture_090_snapshots.md, docs_ru/canon/architecture/modules/architecture_module_inference.md, docs_ru/canon/architecture/modules/architecture_module_recognizer.md | kernel/modules/context.py:409, kernel/modules/protocol.py:94, kernel/snapshots/manager.py:762 |  |
| `kernel_is_world_paused_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_archives.md, docs_ru/dev/events_catalog_scopes.md | kernel/globals/manager.py:554, kernel/modules/context.py:1196, kernel/modules/protocol.py:423 |  |
| `kernel_list_protected_settings_async` | — | kernel/modules/context.py:320, kernel/modules/manager.py:1074, kernel/modules/protocol.py:51 |  |
| `kernel_list_protected_settings_non_atomic` | docs_ru/canon/architecture/kernel/architecture_060_modules.md | kernel/modules/context.py:304, kernel/modules/manager.py:1044, kernel/modules/protocol.py:43 |  |
| `kernel_load_modules_non_atomic` | docs_ru/canon/architecture/kernel/architecture_060_modules.md | kernel/modules/manager.py:317 |  |
| `kernel_load_yaml_document_non_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/kernel.py:748, kernel/modules/context.py:555, kernel/modules/protocol.py:162 |  |
| `kernel_load_yaml_non_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | kernel/kernel.py:728, kernel/modules/context.py:544, kernel/modules/protocol.py:157 |  |
| `kernel_mark_block_corrupted_atomic` | docs_ru/canon/architecture/kernel/architecture_010_message.md | kernel/blocks/manager.py:825 |  |
| `kernel_mark_chunk_corrupted_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:626 |  |
| `kernel_match_wildcard_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_files.md | kernel/kernel.py:695, kernel/modules/context.py:524, kernel/modules/protocol.py:147 |  |
| `kernel_materialize_snapshot_async` | docs_ru/canon/architecture/kernel/architecture_090_snapshots.md | kernel/modules/context.py:389, kernel/modules/protocol.py:85, kernel/snapshots/manager.py:672 |  |
| `kernel_module_exists_atomic` | docs_ru/canon/architecture/kernel/architecture_060_modules.md | kernel/modules/context.py:427, kernel/modules/manager.py:961, kernel/modules/protocol.py:102 |  |
| `kernel_normalize_type_hint_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_043_multimodal.md, docs_ru/canon/architecture/modules/architecture_module_archives.md, docs_ru/canon/architecture/modules/architecture_module_documents.md, docs_ru/canon/architecture/modules/architecture_module_gui.md, docs_ru/canon/architecture/modules/architecture_module_images.md, docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md, docs_ru/canon/architecture/modules/architecture_module_universal_access.md | kernel/modules/context.py:1538, kernel/modules/protocol.py:558, kernel/multimodal/manager.py:451 |  |
| `kernel_notify_atomic` | docs_ru/canon/concept/kernel/concept_040_kernel.md | kernel/modules/context.py:243, kernel/modules/protocol.py:25, kernel/notifications.py:76 |  |
| `kernel_open_snapshot_read_async` | docs_ru/canon/architecture/kernel/architecture_090_snapshots.md | kernel/modules/context.py:384, kernel/modules/protocol.py:84, kernel/snapshots/manager.py:668 |  |
| `kernel_open_world_channel_non_atomic` | — | kernel/channels/manager.py:249 |  |
| `kernel_parse_assertion_tree_non_atomic` | docs_ru/canon/architecture/kernel/architecture_042_rules_engine.md | kernel/modules/context.py:1340, kernel/modules/protocol.py:477, kernel/rules/engine.py:257 |  |
| `kernel_parse_strict_yaml_non_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/appendix_recognizer_tool_right_message.md | kernel/kernel.py:714, kernel/modules/context.py:536, kernel/modules/protocol.py:153 |  |
| `kernel_parse_text_template_non_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/kernel.py:655, kernel/modules/context.py:579, kernel/modules/protocol.py:174 |  |
| `kernel_pause_world_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_recorder.md, docs_ru/dev/events_catalog_scopes.md | kernel/globals/manager.py:538, kernel/modules/context.py:1188, kernel/modules/protocol.py:419 |  |
| `kernel_pin_block_file_atomic` | docs_ru/canon/architecture/kernel/architecture_010_message.md | — |  |
| `kernel_place_message_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:1672 |  |
| `kernel_pour_activity_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:1194 |  |
| `kernel_pour_message_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:1231 |  |
| `kernel_pour_message_content_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:1249 |  |
| `kernel_pour_meta_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:1303 |  |
| `kernel_pour_returning_chunks_atomic` | — | kernel/activities/manager.py:1262 |  |
| `kernel_pour_room_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:1131 |  |
| `kernel_pour_text_extension_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:1271 |  |
| `kernel_prepare_tool_description_non_atomic` | docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md, docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | kernel/modules/context.py:1406, kernel/modules/protocol.py:506, kernel/tools/manager.py:345 |  |
| `kernel_random_below_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/kernel.py:775, kernel/modules/context.py:496, kernel/modules/protocol.py:133 |  |
| `kernel_random_bytes_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_060_modules.md | kernel/kernel.py:765, kernel/modules/context.py:492, kernel/modules/protocol.py:131 |  |
| `kernel_random_float_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/kernel.py:782, kernel/modules/context.py:500, kernel/modules/protocol.py:135 |  |
| `kernel_read_block_async` | docs_ru/canon/architecture/kernel/architecture_010_message.md | kernel/blocks/manager.py:900 |  |
| `kernel_read_default_settings_async` | docs_ru/canon/architecture/kernel/architecture_060_modules.md | kernel/modules/context.py:268, kernel/modules/manager.py:1297, kernel/modules/protocol.py:63 |  |
| `kernel_read_frame_passport_hash_non_atomic` | docs_ru/canon/architecture/kernel/architecture_090_snapshots.md | kernel/modules/context.py:413, kernel/modules/protocol.py:96, kernel/snapshots/manager.py:769 |  |
| `kernel_read_settings_async` | docs_ru/canon/architecture/kernel/architecture_060_modules.md, docs_ru/canon/architecture/modules/architecture_module_basic_tools.md, docs_ru/canon/architecture/modules/architecture_module_safe_shell.md, docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md | kernel/modules/context.py:262, kernel/modules/manager.py:1289, kernel/modules/protocol.py:61 |  |
| `kernel_read_snapshot_async` | docs_ru/canon/architecture/kernel/architecture_090_snapshots.md | kernel/modules/context.py:380, kernel/modules/protocol.py:82, kernel/snapshots/manager.py:784 |  |
| `kernel_rebuild_room_mirror_long_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_090_snapshots.md | kernel/snapshots/manager.py:753 |  |
| `kernel_reclassify_block_atomic` | docs_ru/canon/architecture/kernel/architecture_010_message.md | kernel/blocks/manager.py:838 |  |
| `kernel_register_act_atomic` | docs_ru/canon/architecture/kernel/architecture_041_external_acts.md, docs_ru/dev/events_catalog_scopes.md | kernel/acts/manager.py:280, kernel/modules/context.py:668, kernel/modules/protocol.py:207 |  |
| `kernel_register_agent_room_tool_atomic` | docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md, docs_ru/canon/architecture/modules/architecture_module_roles.md | kernel/modules/context.py:1436, kernel/modules/protocol.py:516, kernel/tools/manager.py:399 |  |
| `kernel_register_agent_room_tool_non_atomic` | docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md, docs_ru/canon/architecture/modules/architecture_module_roles.md | kernel/modules/context.py:1420, kernel/modules/protocol.py:510, kernel/tools/manager.py:354 |  |
| `kernel_register_assertion_atomic` | docs_ru/canon/architecture/kernel/architecture_042_rules_engine.md, docs_ru/dev/events_catalog_scopes.md | kernel/modules/context.py:1345, kernel/modules/protocol.py:479, kernel/rules/engine.py:167 |  |
| `kernel_register_cold_block_atomic` | docs_ru/canon/architecture/kernel/architecture_010_message.md | kernel/blocks/manager.py:583 |  |
| `kernel_register_effector_atomic` | docs_ru/canon/architecture/kernel/architecture_043_multimodal.md, docs_ru/dev/events_catalog_scopes.md | kernel/modules/context.py:1543, kernel/modules/protocol.py:560, kernel/multimodal/manager.py:227 |  |
| `kernel_register_event_kind_atomic` | docs_ru/canon/architecture/kernel/architecture_050_events.md | kernel/events/manager.py:159, kernel/modules/context.py:722, kernel/modules/protocol.py:227 |  |
| `kernel_register_link_block_atomic` | docs_ru/canon/architecture/kernel/architecture_010_message.md | kernel/blocks/manager.py:578 |  |
| `kernel_register_public_function_atomic` | docs_ru/canon/architecture/kernel/architecture_060_modules.md | kernel/modules/context.py:346, kernel/modules/manager.py:1661, kernel/modules/protocol.py:71 |  |
| `kernel_register_remote_block_atomic` | docs_ru/canon/architecture/kernel/architecture_010_message.md | kernel/blocks/manager.py:485 |  |
| `kernel_register_request_handler_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_060_modules.md, docs_ru/canon/architecture/modules/architecture_module_basic_tools.md | kernel/channels/manager.py:589, kernel/modules/context.py:1252, kernel/modules/protocol.py:436 |  |
| `kernel_register_simple_tool_atomic` | docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md | kernel/modules/context.py:1443, kernel/modules/protocol.py:518, kernel/tools/manager.py:410 |  |
| `kernel_register_structure_kind_non_atomic` | docs_ru/canon/architecture/kernel/architecture_078_binary_serialization.md | kernel/serialization/structural/registry.py:150 |  |
| `kernel_register_tool_atomic` | docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md | kernel/modules/context.py:1450, kernel/modules/protocol.py:520, kernel/tools/manager.py:359 |  |
| `kernel_register_tool_non_atomic` | docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md, docs_ru/canon/architecture/modules/architecture_module_roles.md | kernel/modules/context.py:1412, kernel/modules/protocol.py:508, kernel/tools/manager.py:350 |  |
| `kernel_register_tool_room_tool_atomic` | docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md, docs_ru/canon/architecture/modules/architecture_module_basic_tools.md | kernel/modules/context.py:1457, kernel/modules/protocol.py:522, kernel/tools/manager.py:388 |  |
| `kernel_release_all_capture_contexts_of_atomic` | docs_ru/canon/architecture/kernel/architecture_090_snapshots.md | kernel/snapshots/manager.py:347 |  |
| `kernel_release_block_file_atomic` | docs_ru/canon/architecture/kernel/architecture_010_message.md | kernel/blocks/manager.py:1277 |  |
| `kernel_release_capture_context_atomic` | docs_ru/canon/architecture/kernel/architecture_090_snapshots.md | kernel/modules/context.py:370, kernel/modules/protocol.py:78, kernel/snapshots/manager.py:334 |  |
| `kernel_release_run_hold_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:1484, kernel/modules/context.py:784, kernel/modules/protocol.py:455 |  |
| `kernel_release_stdio_handle_of_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/channels/manager.py:861 |  |
| `kernel_release_swap_files_atomic` | docs_ru/canon/architecture/kernel/architecture_010_message.md | — |  |
| `kernel_reload_module_async` | docs_ru/canon/architecture/kernel/architecture_060_modules.md | — |  |
| `kernel_remove_chunk_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/dev/events_catalog_scopes.md | kernel/activities/manager.py:2132, kernel/modules/context.py:1069, kernel/modules/protocol.py:371 |  |
| `kernel_remove_message_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_hints.md, docs_ru/dev/events_catalog_scopes.md | kernel/activities/manager.py:1958, kernel/modules/context.py:1073, kernel/modules/protocol.py:373 |  |
| `kernel_render_text_async` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_042_rules_engine.md, docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md, docs_ru/canon/architecture/modules/architecture_module_inference_effectors.md, docs_ru/canon/architecture/modules/architecture_module_roles.md, docs_ru/canon/concept/modules/concept_module_roles.md | kernel/kernel.py:651, kernel/modules/context.py:591, kernel/modules/protocol.py:179 |  |
| `kernel_render_text_non_atomic` | docs_ru/canon/architecture/modules/architecture_module_compress.md, docs_ru/canon/architecture/modules/architecture_module_hints.md, docs_ru/canon/architecture/modules/architecture_module_recognizer.md | — |  |
| `kernel_render_tool_description_non_atomic` | docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md, docs_ru/canon/architecture/modules/architecture_module_roles.md | — |  |
| `kernel_replace_feed_range_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_autocompress.md, docs_ru/canon/architecture/modules/architecture_module_compress.md | kernel/activities/manager.py:2457, kernel/modules/context.py:1077, kernel/modules/protocol.py:375 |  |
| `kernel_replace_message_content_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_hints.md, docs_ru/dev/events_catalog_scopes.md | kernel/activities/manager.py:2226, kernel/modules/context.py:1110, kernel/modules/protocol.py:382 |  |
| `kernel_replace_messages_by_indexes_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:2615, kernel/modules/context.py:1115, kernel/modules/protocol.py:384 |  |
| `kernel_replace_messages_by_meta_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_roles.md | kernel/activities/manager.py:2560, kernel/modules/context.py:1119, kernel/modules/protocol.py:386 |  |
| `kernel_replace_mirror_feed_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_090_snapshots.md | kernel/activities/manager.py:2434 |  |
| `kernel_replace_or_add_message_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_forwarding.md, docs_ru/canon/architecture/modules/architecture_module_mail.md, docs_ru/canon/architecture/modules/architecture_module_messengers.md, docs_ru/canon/concept/kernel/concept_020_activity.md, docs_ru/canon/concept/kernel/concept_110_emergent_mechanics.md | kernel/activities/manager.py:2395, kernel/modules/context.py:1125, kernel/modules/protocol.py:389 |  |
| `kernel_replace_settings_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/kernel.py:357 |  |
| `kernel_report_error_atomic` | docs_ru/canon/architecture/kernel/architecture_080_errors.md, docs_ru/canon/architecture/modules/architecture_module_recognizer.md, docs_ru/dev/events_catalog_scopes.md | kernel/errors/manager.py:88, kernel/modules/context.py:229, kernel/modules/protocol.py:27 |  |
| `kernel_report_error_non_atomic` | docs_ru/canon/architecture/kernel/architecture_080_errors.md, docs_ru/dev/events_catalog_scopes.md | kernel/errors/manager.py:92, kernel/modules/context.py:234, kernel/modules/protocol.py:29 |  |
| `kernel_request_async` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/channels/manager.py:769 |  |
| `kernel_request_module_async` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_060_modules.md, docs_ru/canon/architecture/modules/architecture_module_basic_tools.md | kernel/channels/manager.py:640, kernel/modules/context.py:1264, kernel/modules/protocol.py:438 |  |
| `kernel_request_temperature_async` | docs_ru/canon/architecture/kernel/architecture_010_message.md | kernel/blocks/manager.py:616 |  |
| `kernel_reset_protected_settings_async` | docs_ru/canon/architecture/kernel/architecture_060_modules.md | kernel/modules/context.py:324, kernel/modules/manager.py:1082, kernel/modules/protocol.py:53 |  |
| `kernel_resolve_binary_chunk_atomic` | — | kernel/activities/manager.py:1786, kernel/modules/context.py:897, kernel/modules/protocol.py:290 |  |
| `kernel_resolve_chunk_atomic` | — | kernel/activities/manager.py:1781, kernel/modules/context.py:893, kernel/modules/protocol.py:289 |  |
| `kernel_restore_execution_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md | kernel/tools/manager.py:1266 |  |
| `kernel_resume_world_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_recorder.md, docs_ru/dev/events_catalog_scopes.md | kernel/globals/manager.py:546, kernel/modules/context.py:1192, kernel/modules/protocol.py:421 |  |
| `kernel_retire_effectors_of_async` | docs_ru/canon/architecture/kernel/architecture_043_multimodal.md | kernel/multimodal/manager.py:331 |  |
| `kernel_retire_file_atomic` | docs_ru/canon/architecture/kernel/architecture_010_message.md | kernel/blocks/manager.py:1301 |  |
| `kernel_retire_tools_of_async` | — | kernel/tools/manager.py:624 |  |
| `kernel_run_holds_of_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:1493 |  |
| `kernel_run_swap_cycle_async` | docs_ru/canon/architecture/kernel/architecture_010_message.md | kernel/blocks/manager.py:1366, kernel/modules/context.py:766, kernel/modules/protocol.py:243 |  |
| `kernel_run_under_world_lock_long_atomic` | — | kernel/world_lock/manager.py:313 |  |
| `kernel_sanitize_path_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/kernel.py:625, kernel/modules/context.py:595, kernel/modules/protocol.py:181 |  |
| `kernel_send_globals_snapshot_atomic` | — | kernel/channels/manager.py:286 |  |
| `kernel_serialize_assertion_tree_non_atomic` | docs_ru/canon/architecture/kernel/architecture_042_rules_engine.md | kernel/modules/context.py:1351, kernel/modules/protocol.py:481, kernel/rules/engine.py:264 |  |
| `kernel_serialize_non_atomic` | docs_ru/canon/architecture/kernel/architecture_078_binary_serialization.md | kernel/serialization/writer.py:288 |  |
| `kernel_serialize_value_non_atomic` | docs_ru/canon/architecture/kernel/architecture_060_modules.md, docs_ru/canon/architecture/kernel/architecture_078_binary_serialization.md | kernel/serialization/writer.py:308 |  |
| `kernel_set_global_variable_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/concept/kernel/concept_040_kernel.md | kernel/globals/manager.py:530 |  |
| `kernel_set_main_room_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_090_snapshots.md | kernel/activities/manager.py:1459 |  |
| `kernel_set_protected_setting_async` | — | kernel/modules/context.py:312, kernel/modules/manager.py:1059, kernel/modules/protocol.py:47 |  |
| `kernel_set_protected_setting_non_atomic` | docs_ru/canon/architecture/kernel/architecture_060_modules.md | kernel/modules/context.py:296, kernel/modules/manager.py:1034, kernel/modules/protocol.py:39 |  |
| `kernel_set_room_shell_state_atomic` | — | kernel/activities/manager.py:1697 |  |
| `kernel_set_settings_secret_async` | docs_ru/canon/architecture/kernel/architecture_060_modules.md, docs_ru/canon/architecture/modules/appendix_gui_settings_markup.md, docs_ru/canon/architecture/modules/architecture_module_basic_tools.md, docs_ru/canon/architecture/modules/architecture_module_gui.md | kernel/modules/context.py:279, kernel/modules/manager.py:1631, kernel/modules/protocol.py:59 |  |
| `kernel_set_snapshot_long_atomic` | docs_ru/canon/architecture/kernel/architecture_000_overview.md, docs_ru/canon/architecture/kernel/architecture_090_snapshots.md, docs_ru/canon/architecture/modules/architecture_module_bootstrap.md, docs_ru/dev/events_catalog_scopes.md | kernel/modules/context.py:394, kernel/modules/protocol.py:87, kernel/snapshots/manager.py:678 |  |
| `kernel_set_tool_enabled_atomic` | docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md | kernel/modules/context.py:1463, kernel/modules/protocol.py:524, kernel/tools/manager.py:567 |  |
| `kernel_shadow_act_atomic` | docs_ru/canon/architecture/kernel/architecture_041_external_acts.md, docs_ru/canon/architecture/kernel/architecture_060_modules.md | kernel/acts/manager.py:443, kernel/modules/context.py:675, kernel/modules/protocol.py:209 |  |
| `kernel_shutdown_async` | docs_ru/canon/architecture/kernel/architecture_030_room.md, docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_060_modules.md, docs_ru/canon/architecture/kernel/architecture_070_lifecycle.md, docs_ru/canon/architecture/kernel/architecture_080_errors.md, docs_ru/canon/architecture/modules/architecture_module_bootstrap.md, docs_ru/dev/events_catalog_scopes.md | kernel/kernel.py:505, kernel/modules/context.py:460, kernel/modules/protocol.py:118 |  |
| `kernel_spawn_self_process_async` | docs_ru/canon/architecture/kernel/architecture_030_room.md, docs_ru/canon/architecture/kernel/architecture_070_lifecycle.md | kernel/rooms/launch.py:62 |  |
| `kernel_spawn_task_non_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_060_modules.md, docs_ru/canon/architecture/kernel/architecture_080_errors.md, docs_ru/canon/architecture/modules/architecture_module_inference_effectors.md, docs_ru/canon/architecture/modules/architecture_module_roles.md | kernel/modules/context.py:338, kernel/modules/manager.py:1132, kernel/modules/protocol.py:69 |  |
| `kernel_start_broadcast_atomic` | — | kernel/channels/manager.py:412 |  |
| `kernel_stop_tool_executions_of_atomic` | — | kernel/tools/manager.py:594 |  |
| `kernel_string_similarity_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_files.md | kernel/kernel.py:709, kernel/modules/context.py:532, kernel/modules/protocol.py:151 |  |
| `kernel_subscribe_atomic` | docs_ru/canon/architecture/kernel/architecture_050_events.md | kernel/events/manager.py:218, kernel/modules/context.py:735, kernel/modules/protocol.py:231 |  |
| `kernel_suggest_attachments_atomic` | — | kernel/activities/manager.py:1813, kernel/modules/context.py:889, kernel/modules/protocol.py:288 |  |
| `kernel_take_deferred_files_atomic` | docs_ru/canon/architecture/kernel/architecture_010_message.md | kernel/blocks/manager.py:1316 |  |
| `kernel_tool_exists_atomic` | docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md | kernel/modules/context.py:1467, kernel/modules/protocol.py:526, kernel/tools/manager.py:673 |  |
| `kernel_try_capture_stdio_handle_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_070_lifecycle.md, docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | kernel/channels/manager.py:824, kernel/modules/context.py:1293, kernel/modules/protocol.py:447 |  |
| `kernel_try_create_room_atomic` | docs_ru/canon/architecture/kernel/architecture_030_room.md | — |  |
| `kernel_try_read_block_atomic` | docs_ru/canon/architecture/kernel/architecture_010_message.md | kernel/blocks/manager.py:849 |  |
| `kernel_try_render_text_non_atomic` | docs_ru/canon/architecture/kernel/architecture_000_overview.md, docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_042_rules_engine.md, docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md, docs_ru/canon/architecture/modules/architecture_module_budget_control.md, docs_ru/canon/architecture/modules/architecture_module_forwarding.md, docs_ru/canon/architecture/modules/architecture_module_gui.md, docs_ru/canon/architecture/modules/architecture_module_hardware.md, docs_ru/canon/architecture/modules/architecture_module_recognizer.md, docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md | kernel/kernel.py:646, kernel/modules/context.py:607, kernel/modules/protocol.py:187 |  |
| `kernel_unblock_act_atomic` | docs_ru/canon/architecture/kernel/architecture_041_external_acts.md, docs_ru/canon/architecture/modules/architecture_module_process_manager.md, docs_ru/canon/concept/modules/concept_module_process_manager.md | kernel/acts/manager.py:371, kernel/modules/context.py:624, kernel/modules/protocol.py:193 |  |
| `kernel_unblock_acts_of_atomic` | docs_ru/canon/architecture/kernel/architecture_041_external_acts.md | kernel/acts/manager.py:393 |  |
| `kernel_unload_module_async` | docs_ru/canon/architecture/kernel/architecture_060_modules.md | — |  |
| `kernel_unregister_all_public_functions_of_atomic` | — | kernel/modules/manager.py:1705 |  |
| `kernel_unregister_public_function_atomic` | docs_ru/canon/architecture/kernel/architecture_060_modules.md | kernel/modules/context.py:354, kernel/modules/manager.py:1691, kernel/modules/protocol.py:74 |  |
| `kernel_unregister_request_handler_atomic` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_060_modules.md | kernel/channels/manager.py:615, kernel/modules/context.py:1258, kernel/modules/protocol.py:437 |  |
| `kernel_unregister_request_handlers_of_atomic` | — | kernel/channels/manager.py:630 |  |
| `kernel_unshadow_act_atomic` | docs_ru/canon/architecture/kernel/architecture_041_external_acts.md | kernel/acts/manager.py:480, kernel/modules/context.py:681, kernel/modules/protocol.py:211 |  |
| `kernel_unshadow_all_of_atomic` | docs_ru/canon/architecture/kernel/architecture_041_external_acts.md | kernel/acts/manager.py:494 |  |
| `kernel_unsubscribe_all_of_atomic` | — | kernel/events/manager.py:321 |  |
| `kernel_unsubscribe_atomic` | docs_ru/canon/architecture/kernel/architecture_050_events.md | kernel/events/manager.py:299, kernel/modules/context.py:741, kernel/modules/protocol.py:233 |  |
| `kernel_update_module_settings_async` | docs_ru/canon/architecture/kernel/architecture_060_modules.md | — |  |
| `kernel_update_tool_atomic` | docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md, docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | kernel/modules/context.py:1471, kernel/modules/protocol.py:528, kernel/tools/manager.py:471 |  |
| `kernel_validate_tool_call_atomic` | — | kernel/modules/context.py:1398, kernel/modules/protocol.py:502, kernel/tools/manager.py:707 |  |
| `kernel_wait_activity_gone_async` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/activities/manager.py:1643, kernel/modules/context.py:1129, kernel/modules/protocol.py:391 |  |
| `kernel_wait_world_resumed_async` | docs_ru/canon/architecture/kernel/architecture_020_activity.md, docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_archives.md | kernel/globals/manager.py:575, kernel/modules/context.py:1200, kernel/modules/protocol.py:425 |  |
| `kernel_world_lock_acquire_async` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_basic_tools.md, docs_ru/canon/architecture/modules/architecture_module_interroom.md | kernel/modules/context.py:1271, kernel/modules/protocol.py:439, kernel/world_lock/manager.py:243 |  |
| `kernel_world_lock_release_async` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/modules/context.py:1276, kernel/modules/protocol.py:440, kernel/world_lock/manager.py:271 |  |
| `kernel_write_settings_async` | docs_ru/canon/architecture/kernel/architecture_060_modules.md, docs_ru/canon/architecture/modules/architecture_module_basic_tools.md | kernel/modules/context.py:273, kernel/modules/manager.py:1302, kernel/modules/protocol.py:65 |  |
| `kernel_write_snapshot_async` | docs_ru/canon/architecture/kernel/architecture_090_snapshots.md | kernel/modules/context.py:376, kernel/modules/protocol.py:80, kernel/snapshots/manager.py:780 |  |

## Классы ядра

_префикс `Kernel` — привилегия ядра_

| Имя | Док | Код | Примечание |
|---|---|---|---|
| `Kernel` | — | kernel/kernel.py:87 |  |
| `KernelActivityManager` | docs_ru/canon/architecture/kernel/architecture_000_overview.md, docs_ru/canon/architecture/kernel/architecture_020_activity.md, docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md, docs_ru/canon/architecture/kernel/architecture_050_events.md | kernel/activities/manager.py:267 |  |
| `KernelActsNotReadyError` | — | kernel/system_acts.py:25 |  |
| `KernelAlreadyAliveError` | — | kernel/kernel.py:66 |  |
| `KernelBlockManager` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/blocks/manager.py:101 |  |
| `KernelBuildPhaseError` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/kernel.py:70 |  |
| `KernelChannelManager` | — | kernel/channels/manager.py:87 |  |
| `KernelClock` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/clock/manager.py:144 |  |
| `KernelConfig` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_060_modules.md | kernel/config.py:87 |  |
| `KernelConfigError` | — | kernel/config.py:48 |  |
| `KernelErrorManager` | docs_ru/canon/architecture/kernel/architecture_080_errors.md | kernel/errors/manager.py:61 |  |
| `KernelEventManager` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_050_events.md | kernel/events/manager.py:83 |  |
| `KernelExternalActsManager` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_041_external_acts.md, docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md, docs_ru/canon/concept/kernel/concept_040_kernel.md | kernel/acts/manager.py:77 |  |
| `KernelFileSystemWatcher` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/file_watch/watcher.py:126 |  |
| `KernelFileWatch` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/file_watch/manager.py:46 |  |
| `KernelGateError` | — | kernel/atomic.py:67 |  |
| `KernelGlobalVariablesManager` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_070_lifecycle.md | kernel/globals/manager.py:91 |  |
| `KernelIntegrityError` | — | kernel/integrity.py:32 |  |
| `KernelLock` | docs_ru/canon/architecture/kernel/architecture_000_overview.md, docs_ru/canon/architecture/kernel/architecture_006_sync_primitives.md, docs_ru/canon/architecture/kernel/architecture_010_message.md, docs_ru/canon/architecture/kernel/architecture_030_room.md, docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_041_external_acts.md, docs_ru/canon/architecture/kernel/architecture_043_multimodal.md, docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md, docs_ru/canon/architecture/kernel/architecture_050_events.md, docs_ru/canon/architecture/kernel/architecture_070_lifecycle.md, docs_ru/canon/architecture/kernel/architecture_090_snapshots.md, docs_ru/canon/architecture/modules/architecture_module_hints.md, docs_ru/canon/concept/kernel/concept_085_generation_sync.md, docs_ru/dev/events_catalog_scopes.md | kernel/lock.py:95 |  |
| `KernelModuleManager` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_050_events.md, docs_ru/canon/architecture/kernel/architecture_060_modules.md, docs_ru/dev/events_catalog_scopes.md | kernel/modules/manager.py:214 |  |
| `KernelMultimodalManager` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_043_multimodal.md | kernel/multimodal/manager.py:63 |  |
| `KernelNotAliveError` | — | kernel/kernel.py:74 |  |
| `KernelNotifications` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/notifications.py:65 |  |
| `KernelRoomManager` | — | kernel/rooms/manager.py:43 |  |
| `KernelRulesEngine` | docs_ru/canon/architecture/kernel/architecture_000_overview.md, docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_042_rules_engine.md | kernel/rules/engine.py:55 |  |
| `KernelSettings` | docs_ru/canon/architecture/kernel/architecture_060_modules.md | kernel/settings.py:576 |  |
| `KernelSnapshotManager` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/snapshots/manager.py:87 |  |
| `KernelStopwatch` | — | kernel/clock/manager.py:57 |  |
| `KernelSubsystem` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md | kernel/subsystem.py:17 |  |
| `KernelToolManager` | docs_ru/canon/architecture/kernel/architecture_020_activity.md, docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md | kernel/tools/manager.py:171 |  |
| `KernelUnpackContext` | — | kernel/serialization/structural/context.py:327 |  |
| `KernelWorldLockManager` | — | kernel/world_lock/manager.py:86 |  |

## Глобальные переменные ядерного сегмента

_объявлены в `040` §5.1; классового постфикса у переменной нет и быть не может_

| Имя | Док | Код | Примечание |
|---|---|---|---|
| `kernel_hash` | docs_ru/canon/architecture/kernel/architecture_090_snapshots.md | — |  |
| `kernel_language` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_basic_tools.md, docs_ru/canon/architecture/modules/architecture_module_download.md, docs_ru/canon/architecture/modules/architecture_module_gui.md, docs_ru/canon/architecture/modules/architecture_module_hardware.md, docs_ru/canon/architecture/modules/architecture_module_idle_guard.md, docs_ru/canon/architecture/modules/architecture_module_inference.md, docs_ru/canon/architecture/modules/architecture_module_inference_effectors.md, docs_ru/canon/architecture/modules/architecture_module_loop_guard.md | — |  |
| `kernel_local_cpu_count` | docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/modules/architecture_module_graphics3d.md, docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `kernel_local_environment` | docs_ru/canon/architecture/kernel/architecture_090_snapshots.md | — |  |
| `kernel_pause` | docs_ru/canon/architecture/kernel/architecture_020_activity.md, docs_ru/canon/architecture/kernel/architecture_040_kernel.md, docs_ru/canon/architecture/kernel/architecture_044_kernel_tools.md, docs_ru/canon/architecture/kernel/architecture_090_snapshots.md, docs_ru/canon/architecture/modules/architecture_module_clipboard.md, docs_ru/canon/architecture/modules/architecture_module_compress.md, docs_ru/canon/architecture/modules/architecture_module_download.md, docs_ru/canon/architecture/modules/architecture_module_graphics3d.md, docs_ru/canon/architecture/modules/architecture_module_hardware.md, docs_ru/canon/architecture/modules/architecture_module_images.md, docs_ru/canon/architecture/modules/architecture_module_inference.md, docs_ru/canon/architecture/modules/architecture_module_local_engines.md, docs_ru/canon/architecture/modules/architecture_module_process_manager.md, docs_ru/canon/architecture/modules/architecture_module_python_scripts.md, docs_ru/canon/architecture/modules/architecture_module_recorder.md, docs_ru/canon/architecture/modules/architecture_module_resource_locks.md, docs_ru/canon/architecture/modules/architecture_module_safe_shell.md, docs_ru/canon/architecture/modules/architecture_module_shell_commands.md, docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md, docs_ru/canon/architecture/modules/architecture_module_typhon_light.md, docs_ru/canon/architecture/modules/architecture_module_video_audio.md, docs_ru/canon/concept/kernel/concept_040_kernel.md | — |  |

## Акты внешнего взаимодействия

_`домен.объект.операция`_

| Имя | Док | Код | Примечание |
|---|---|---|---|
| `architecture_module_net.md` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `block.delete` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `block.link` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `block.stat` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `block.unlink` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `block.warm` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `clipboard.change.wait` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md, docs_ru/canon/architecture/modules/architecture_module_clipboard.md | — |  |
| `clipboard.content.append` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md, docs_ru/canon/architecture/modules/architecture_module_clipboard.md | — |  |
| `clipboard.content.clear` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md, docs_ru/canon/architecture/modules/architecture_module_clipboard.md | — |  |
| `clipboard.content.info` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md, docs_ru/canon/architecture/modules/architecture_module_clipboard.md | — |  |
| `clipboard.content.read` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md, docs_ru/canon/architecture/modules/architecture_module_clipboard.md | — |  |
| `clipboard.content.write` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md, docs_ru/canon/architecture/modules/architecture_module_clipboard.md | — |  |
| `db.execute` | docs_ru/canon/architecture/modules/architecture_module_local_db.md | — |  |
| `db.query` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md, docs_ru/canon/architecture/modules/architecture_module_local_db.md | — |  |
| `db.schema.describe_table` | docs_ru/canon/architecture/modules/architecture_module_local_db.md | — |  |
| `db.schema.list_tables` | docs_ru/canon/architecture/modules/architecture_module_local_db.md | — |  |
| `design_tracing_and_replay.md` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `environment.close_write` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `environment.read` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `environment.write` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `fs.dir.create` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `fs.dir.delete` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `fs.dir.list` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `fs.drive.list` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `fs.file.append` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `fs.file.delete` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `fs.file.exists` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `fs.file.info` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `fs.file.link_info` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `fs.file.link_info_async` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `fs.file.read` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `fs.file.rename` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `fs.file.session.close` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `fs.file.session.flush` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `fs.file.session.open` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `fs.file.session.read` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `fs.file.session.seek` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `fs.file.session.tell` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `fs.file.session.truncate` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `fs.file.session.write` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `fs.file.write` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `fs.tree.begin` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `fs.tree.finish` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `fs.tree.next` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `fs.watch.begin` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `fs.watch.finish` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `fs.watch.next` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `hw.audio.play` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md, docs_ru/canon/architecture/modules/architecture_module_peripherals.md | — |  |
| `hw.camera.capture` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md, docs_ru/canon/architecture/modules/architecture_module_peripherals.md | — |  |
| `hw.devices.list` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md, docs_ru/canon/architecture/modules/architecture_module_peripherals.md | — |  |
| `hw.display.show` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md, docs_ru/canon/architecture/modules/architecture_module_peripherals.md | — |  |
| `hw.printer.print` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md, docs_ru/canon/architecture/modules/architecture_module_peripherals.md | — |  |
| `hw.scanner.scan` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md, docs_ru/canon/architecture/modules/architecture_module_peripherals.md | — |  |
| `inference.generation.begin` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `inference.generation.finish` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `inference.generation.next` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `inference.models.list` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `mail.list` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md, docs_ru/canon/architecture/modules/architecture_module_mail.md | — |  |
| `mail.search` | docs_ru/canon/architecture/modules/architecture_module_mail.md | — |  |
| `mail.send` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md, docs_ru/canon/architecture/modules/architecture_module_mail.md | — |  |
| `mail.store` | docs_ru/canon/architecture/modules/architecture_module_mail.md | — |  |
| `messenger.action` | docs_ru/canon/architecture/modules/architecture_module_messengers.md | — |  |
| `messenger.chat_info` | docs_ru/canon/architecture/modules/architecture_module_messengers.md | — |  |
| `messenger.send` | docs_ru/canon/architecture/modules/architecture_module_messengers.md | — |  |
| `net.http_client.request` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `net.http_client.stream.begin` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `net.http_server.accept.begin` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `net.http_server.close` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `net.http_server.listen` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `net.http_server.send` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `net.http_server.upgrade_ws` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `net.local.addresses` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `net.resource.info` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `net.tcp.close` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `net.tcp.connect` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `net.tcp.listen` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `net.tcp.write` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `net.ws.close` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `net.ws.connect` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `net.ws.send` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `os.listdir` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `proc.affinity` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `proc.alive` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `proc.alive_async` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `proc.kill` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `proc.priority` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `proc.spawn` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `proc.terminate` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `proc.wait` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `protected.commit` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `protected.key_read` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `protected.key_write` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `protected.keystore.dpapi.protect` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `protected.keystore.keychain.store` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `protected.keystore.secret_service.store` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `protected.lock` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `protected.read` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `protected.read_generation` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `protected.reset` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `protected.unlock` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `settings.bin` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `settings.lock` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `shttp.request.send` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `shttp.server.begin` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `shttp.server.finish` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `shttp.server.next` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `ssh.copy_from` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `ssh.copy_to` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `ssh.exec` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `ssh.run.begin` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `ssh.run.finish` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `ssh.run.next` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `stdio.close` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `stdio.read.begin` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `stdio.read.begin_sync` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `stdio.read.finish` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `stdio.read.finish_sync` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `stdio.read.next` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `stdio.read.next_sync` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `stdio.self` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `stdio.write` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `stdio.write_sync` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `sys.cpu_count` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `sys.env.get` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `sys.executable` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `sys.hostname` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `sys.locale` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `sys.machine.passport` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `sys.memory.info` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `sys.pid` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `sys.platform` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `sys.process.alive` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `sys.process.list` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `sys.process.start_token` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `sys.random.bytes` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `sys.time.local` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `sys.time.monotonic` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `sys.time.now` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `vdisk.fs.copy_in` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `vdisk.fs.copy_out` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `vdisk.volume.create` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `vdisk.volume.delete` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `vdisk.volume.dump` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `vdisk.volume.list` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `vdisk.volume.load` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `watch.add` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `watch.begin` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `watch.finish` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `watch.next` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `watch.remove` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |
| `watch.stamp` | docs_ru/canon/architecture/kernel/architecture_041_builtin_acts.md | — |  |

## Утверждения

_`<неймспейс>.<проверка>`_

| Имя | Док | Код | Примечание |
|---|---|---|---|
| `activity.is_ancestor_of_caller` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `activity.is_descendant_of_caller` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `any.is_provided` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `any.value_in` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `archive.content_match_count_in_range` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `archive.every_content_matches` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `archive.every_name_matches` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `archive.every_size_matches` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `archive.is_content` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `archive.is_encrypted` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `archive.is_supported` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `archive.listable_without_extract` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `archive.member_count_in_range` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `archive.name_match_count_in_range` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `archive.size_match_count_in_range` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `archive.total_size_matches` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `archive.type_in` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `assertion.has_nested` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `assertion.registered_by` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `audio.band_peak_db` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `audio.dominant_frequency` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `audio.duration` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `audio.is_aac` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `audio.is_content` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `audio.is_encoded` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `audio.is_flac` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `audio.is_mpeg` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `audio.is_ogg` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `audio.is_pcm` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `audio.is_wav` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `audio.peak_db` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `audio.sample_format` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `audio.sample_rate` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `audio.silence_seconds` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `audio.track_count` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `audio.tracks_all` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `audio.tracks_at_least` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `audio.tracks_at_most` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `audio.within_model_limits` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `binary.contains_signature` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `binary.content_type_is` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `binary.filled_with` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `binary.head_contains_signature` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `binary.signature_matches` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `bool.all` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `bool.at_least_n` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `bool.at_most_n` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `bool.none` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `bool.not` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `bytes.all_equal` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `bytes.at_least_n_equal` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `bytes.ends_with` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `bytes.filled_with_from` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `bytes.filled_with_until` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `bytes.has_magic` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `bytes.length_in_range` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `bytes.sequence_count_in_range` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `bytes.starts_with` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `calculate.inputs` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `chunk.binary_asserts` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `chunk.content_asserts` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `chunk.each_asserts` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `chunk.equals_bytes` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `chunk.equals_text` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `chunk.has_magic` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `chunk.has_magic_or_hint` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `chunk.hint_asserts` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `chunk.is_binary_with_size_in_range` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `chunk.is_empty` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `chunk.is_text_with_length_in_range` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `chunk.meta_asserts` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `chunk.size_in_range` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `chunk.text_asserts` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `chunk.token_count_in_range` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `const.false` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `const.true` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `dict.at_least_n_keys` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `dict.at_least_n_values` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `dict.each_key` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `dict.each_value` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `dict.has_key` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `dict.no_key` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `dict.no_value` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `dict.size_in_range` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `dict.value_asserts` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `document.has_tables` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `document.is_content` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `document.is_encrypted` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `document.is_pdf` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `document.is_text_source` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `document.measure` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `document.page_count_in_range` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `dt.day_asserts` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `dt.hour_asserts` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `dt.in_range` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `dt.is_leap_year` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `dt.minute_asserts` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `dt.month_asserts` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `dt.now_asserts` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `dt.second_asserts` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `dt.week_of_year_asserts` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `dt.weekday_in` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `dt.year_asserts` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `error.always_raise` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `error.missing_assertion` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `file.crc32_equals` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `file.is_binary` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `file.is_text` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `file.size_le` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `image.colorspace_in` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image.frame_count_in_range` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image.has_alpha` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image.height_in_range` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image.height_multiple_of` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image.is_color` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image.is_content` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image.is_raster` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image.is_raw` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image.is_vector` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image.long_side_in_range` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image.measure` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image.short_side_in_range` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image.size_multiple_of` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image.width_in_range` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image.width_multiple_of` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image.within_model_limits` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `list.at_least_n` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `list.concatenated_asserts` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `list.each` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `list.filtered_asserts` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `list.flattened_asserts` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `list.geometric_mean_asserts` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `list.mean_asserts` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `list.median_asserts` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `list.none` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `list.nth_asserts` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `list.size_in_range` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `list.sorted_asserts` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `list.sum_asserts` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `list.variance_asserts` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `msg.at_least_n_binary_chunks_with_magic` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `msg.at_least_n_chunks` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `msg.at_most_n_binary_chunks_with_magic` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `msg.at_most_n_chunks` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `msg.author_is` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `msg.chunk_count_in_range` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `msg.chunk_hints_only_from` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `msg.each_binary_chunk_with_magic` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `msg.each_chunk` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `msg.flattened_text_contains` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `msg.has_binary_chunk_with_magic` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `msg.has_binary_chunks` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `msg.has_binary_content` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `msg.has_chunk_with_hint` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `msg.has_chunks` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `msg.has_content` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `msg.has_meta_key` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `msg.has_text_chunk_containing` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `msg.has_text_chunks` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `msg.has_text_content` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `msg.meta_asserts` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `msg.meta_equals` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `msg.meta_value_matches` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `msg.older_than` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `msg.text_equals` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `msg.timestamp_after` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `msg.timestamp_before` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `msg.timestamp_equals` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `msg.total_binary_bytes_in_range` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `msg.total_bytes_in_range` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `msg.total_text_length_in_range` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `msg.total_token_count_in_range` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `msg.younger_than` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `num.abs_asserts` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `num.abs_equals` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `num.abs_greater_or_equal` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `num.abs_greater_than` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `num.abs_less_or_equal` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `num.abs_less_than` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `num.bit_length_in_range` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `num.digits_as_list` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `num.greater_or_equal` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `num.greater_than` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `num.in_range` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `num.is_finite` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `num.is_finite_in_range` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `num.is_infinity` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `num.is_integer` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `num.is_multiple_of` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `num.is_nan` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `num.is_nan_or_infinity` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `num.is_number` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `num.less_or_equal` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `num.less_than` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `patch.each_target` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `path.canonical_assert` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `path.each_in_list` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `path.exists` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `path.ext_in` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `path.inside` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `path.is_dir` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `path.is_file` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `path.matches_glob` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `path.no_case_twins` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `path.on_real` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `path.on_virtual` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `path.starts_with` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `process_arguments.count_in_range` | docs_ru/canon/architecture/modules/architecture_module_shell_commands.md | — |  |
| `process_arguments.each` | docs_ru/canon/architecture/modules/architecture_module_shell_commands.md | — |  |
| `process_arguments.starts_with` | docs_ru/canon/architecture/modules/architecture_module_shell_commands.md | — |  |
| `roles.team_state_asserts` | docs_ru/canon/architecture/modules/architecture_module_roles.md | — |  |
| `safe_shell.command_is_baseline` | docs_ru/canon/architecture/modules/architecture_module_safe_shell.md | — |  |
| `safe_shell.line_has_no_constructs` | docs_ru/canon/architecture/modules/architecture_module_safe_shell.md | — |  |
| `safe_shell.line_is_single_listed` | docs_ru/canon/architecture/modules/architecture_module_safe_shell.md | — |  |
| `safe_shell.line_uses_only_listed` | docs_ru/canon/architecture/modules/architecture_module_safe_shell.md | — |  |
| `scene.check_clean` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `scene.is_content` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `scene.measure` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `scene.render_cost` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `str.alternation_as_list` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.as_number` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.as_yaml` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.at_least_n_words` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.at_most_n_words` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.chars_only_from` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.contains` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.contains_any_of` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.contains_any_of_chars` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.contains_none_of` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.contains_none_of_chars` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.each_word` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.ends_with` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.fragments_only_from` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.has_repeating_pattern` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.is_absolute_path` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.is_prefix_of` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.is_relative_path` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.is_substring_of` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.is_suffix_of` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.is_valid_path` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.length_in_range` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.matches_wildcard` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.norm` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.norm.brackets_unified` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.norm.cased` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.norm.deduped` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.norm.homoglyphs_unified` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.norm.layout_switched` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.norm.mapped` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.norm.remapped_by_pairs` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.norm.trimmed` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.numbers_as_list` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.prefix_until_in` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.slice_after` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.slice_between` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.split_at_least_n` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.split_each` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.split_none` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.split_nth_asserts` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.starts_with` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.suffix_from_last_in` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.token_count_in_range` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.value_in` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `str.with_replacements` | docs_ru/canon/architecture/kernel/architecture_042_builtin_assertions.md | — |  |
| `video.duration` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `video.has_subtitles` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `video.height` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `video.is_content` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `video.is_decodable` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `video.is_h264` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `video.is_mp2t` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `video.is_mp4` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `video.is_quicktime` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `video.is_webm` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `video.is_x_matroska` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `video.width` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `video.within_model_limits` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |

## Эффекторы

_конвенция имени ждёт вердикта — обе формы попадают как найдены_

| Имя | Док | Код | Примечание |
|---|---|---|---|
| `analyzer_any_typhon_code` | docs_ru/canon/architecture/modules/architecture_module_typhon_light.md | — |  |
| `analyzer_any_typhon_expression` | docs_ru/canon/architecture/modules/architecture_module_typhon_light.md | — |  |
| `analyzer_application_pdf_is_content` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `analyzer_archive_integrity` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `analyzer_archive_integrity_steps` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `analyzer_archive_is_content` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `analyzer_archive_structure` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `analyzer_archive_types` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `analyzer_audio_band_peak_db` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `analyzer_audio_info` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `analyzer_audio_is_content` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `analyzer_audio_tracks` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `analyzer_document_is_content` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `analyzer_document_layout` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `analyzer_image_is_content` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `analyzer_model_check` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `analyzer_model_is_content` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `analyzer_model_measure` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `analyzer_model_references` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `analyzer_model_version_key` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `analyzer_text_regex_count` | docs_ru/canon/architecture/modules/architecture_module_typhon_light.md | — |  |
| `analyzer_video_info` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `analyzer_video_is_content` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `converter_application_gzip_extract` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `converter_application_pdf_extract` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `converter_application_vnd_openxmlformats_officedocument_presentationml_presentation_extract` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `converter_application_vnd_openxmlformats_officedocument_spreadsheetml_sheet_extract` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `converter_application_vnd_openxmlformats_officedocument_wordprocessingml_document_extract` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `converter_application_vnd_rar_extract` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `converter_application_x_7z_compressed_extract` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `converter_application_x_archive_extract` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `converter_application_x_bzip2_extract` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `converter_application_x_cpio_extract` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `converter_application_x_tar_extract` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `converter_application_x_xz_extract` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `converter_application_zip_extract` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `converter_archive_extract_steps` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `converter_archive_report` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `converter_audio_spectrogram` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `converter_audio_spectrogram_text` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `converter_audio_window` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `converter_document_from_markup` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `converter_document_overview` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `converter_document_qr_read` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `converter_document_render_bmp` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `converter_document_render_png` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `converter_document_render_svg` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `converter_document_to_pdf` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `converter_image_color_scope` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `converter_image_colorspace` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `converter_image_depth` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `converter_image_depth_extra` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `converter_image_metafile_to_svg` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `converter_image_to_ascii` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `converter_model_ascii` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `converter_model_ascii_views` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `converter_model_render` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `converter_model_render_live` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `converter_model_sketch_svg` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `converter_model_text` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `converter_model_view` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `converter_model_view_image` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `converter_model_views` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `converter_pack_bzip2` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `converter_pack_gzip` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `converter_pack_tar` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `converter_pack_tar_bz2` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `converter_pack_tar_gz` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `converter_pack_tar_xz` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `converter_pack_xz` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `converter_pack_zip` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `converter_video_frame_samples` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `converter_video_keyframes` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `converter_video_keyframes_subtitles` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `converter_video_mp2t_extract` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `converter_video_mp4_extract` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `converter_video_overview` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `converter_video_overview_frames` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `converter_video_quicktime_extract` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `converter_video_storyboard_frames` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `converter_video_subtitles` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `converter_video_webm_extract` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `converter_video_x_matroska_extract` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `decoder_audio_aac` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `decoder_audio_flac` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `decoder_audio_mpeg` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `decoder_audio_ogg` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `decoder_audio_wav` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `decoder_image_vnd_radiance` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `decoder_image_x_exr` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `decoder_model_x_sat` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `encoder_archive_zip` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `encoder_audio_mpeg` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `encoder_audio_wav` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `encoder_image_apng` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `encoder_image_gif` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `encoder_image_jpeg` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `encoder_image_png` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `encoder_image_vnd_radiance` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `encoder_image_x_exr` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `encoder_model_x_sat` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `generator_audio_tone` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `generator_document_chart` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `generator_document_code` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `generator_document_formula` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `generator_document_office` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `generator_document_pdf` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `generator_model_scene` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `processor_any_typhon_code` | docs_ru/canon/architecture/modules/architecture_module_typhon_light.md | — |  |
| `processor_any_typhon_expression` | docs_ru/canon/architecture/modules/architecture_module_typhon_light.md | — |  |
| `processor_audio_apply` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `processor_audio_concat` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `processor_audio_fit` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `processor_audio_merge` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `processor_audio_strip_silence` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `processor_document_apply` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `processor_image_apply` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `processor_image_collage` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `processor_image_fit` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `processor_image_storyboard` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `processor_model_apply` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `processor_text_regex_filter_lines` | docs_ru/canon/architecture/modules/architecture_module_typhon_light.md | — |  |
| `processor_text_regex_split` | docs_ru/canon/architecture/modules/architecture_module_typhon_light.md | — |  |
| `processor_text_regex_sub` | docs_ru/canon/architecture/modules/architecture_module_typhon_light.md | — |  |

## Тулы

_имена, которыми агент зовёт действие из ленты_

| Имя | Док | Код | Примечание |
|---|---|---|---|
| `7z` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `add_modifier` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `add_office_chart` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `add_office_shape` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `analyze_model` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `append_binary_file` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `append_markdown_section` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `append_to_file` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `apply_diff` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `apply_patch` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `archive_create` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `archive_extract` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `archive_list` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `archive_test` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `archive_tree` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `ask_user` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `assign_role` | docs_ru/canon/architecture/modules/architecture_module_roles.md | — |  |
| `assign_role_interroom` | docs_ru/canon/architecture/modules/architecture_module_roles.md | — |  |
| `audio_compare` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `audio_concat` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `audio_convert` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `audio_delete_fragment` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `audio_dtmf` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `audio_filter` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `audio_gain` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `audio_generate` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `audio_info` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `audio_keep_fragment` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `audio_measure` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `audio_merge` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `audio_silence` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `audio_spectrogram` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `audio_spectrum` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `audio_strip_silence` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `audio_summarize` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `bevel_edges` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `block_tools_interroom` | docs_ru/canon/architecture/modules/architecture_module_roles.md | — |  |
| `boolean_operation` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `bridge_faces` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `cad_boolean` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `cad_chamfer` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `cad_create_part` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `cad_extrude` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `cad_history` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `cad_hole` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `cad_revolve` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `cad_sketch` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `cad_workplane` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `calculate` | docs_ru/canon/architecture/modules/architecture_module_typhon_light.md | — |  |
| `calculate_file_hash` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `cancel_wait` | docs_ru/canon/architecture/modules/architecture_module_basic_tools.md | — |  |
| `capture_camera` | docs_ru/canon/architecture/modules/architecture_module_peripherals.md | — |  |
| `change_language` | docs_ru/canon/architecture/modules/architecture_module_basic_tools.md | — |  |
| `chat_mirror` | docs_ru/canon/architecture/modules/architecture_module_messengers.md | — |  |
| `check_binary_filled` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `check_engine_update` | docs_ru/canon/architecture/modules/architecture_module_local_engines.md | — |  |
| `check_model_updates` | docs_ru/canon/architecture/modules/architecture_module_local_models.md | — |  |
| `check_port` | docs_ru/canon/architecture/modules/architecture_module_net.md | — |  |
| `convert_document` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `copy_file` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `create_agent` | docs_ru/canon/architecture/modules/architecture_module_roles.md | — |  |
| `create_agent_extended` | docs_ru/canon/architecture/modules/architecture_module_roles.md | — |  |
| `create_agent_room` | docs_ru/canon/architecture/modules/architecture_module_roles.md | — |  |
| `create_binary_file` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `create_curve` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `create_directory` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `create_document` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `create_document_gost` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `create_file` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `create_global_disk` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `create_mirror_agent` | docs_ru/canon/architecture/modules/architecture_module_messengers.md | — |  |
| `create_object` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `create_shading_global_disk` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `create_shading_virtual_disk` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `create_virtual_disk` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `curve_to_mesh` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `delete_file` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `delete_global_disk` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `delete_model` | docs_ru/canon/architecture/modules/architecture_module_local_models.md | — |  |
| `delete_object` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `delete_virtual_disk` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `describe_db_table` | docs_ru/canon/architecture/modules/architecture_module_external_db.md | — |  |
| `describe_package` | docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md | — |  |
| `describe_table` | docs_ru/canon/architecture/modules/architecture_module_local_db.md | — |  |
| `diff_files` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `display` | docs_ru/canon/architecture/modules/architecture_module_peripherals.md | — |  |
| `download` | docs_ru/canon/architecture/modules/architecture_module_download.md | — |  |
| `download_async` | docs_ru/canon/architecture/modules/architecture_module_download.md | — |  |
| `download_inline` | docs_ru/canon/architecture/modules/architecture_module_download.md | — |  |
| `download_model` | docs_ru/canon/architecture/modules/architecture_module_local_models.md | — |  |
| `dump_virtual_disk` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `duplicate_object` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `edit_binary_file` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `edit_document` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `edit_file` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `edit_markdown_section` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `edit_message` | docs_ru/canon/architecture/modules/architecture_module_basic_tools.md | — |  |
| `edit_message_interroom` | docs_ru/canon/architecture/modules/architecture_module_basic_tools.md | — |  |
| `engine_status` | docs_ru/canon/architecture/modules/architecture_module_local_engines.md | — |  |
| `execute_db` | docs_ru/canon/architecture/modules/architecture_module_external_db.md | — |  |
| `exiftool` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `expand_tool_batch` | docs_ru/canon/architecture/modules/architecture_module_roles.md | — |  |
| `export_model` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `extract_images` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `extract_tables` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `extrude_faces` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `fetch` | docs_ru/canon/architecture/modules/architecture_module_universal_access.md | — |  |
| `find_agents_by_role` | docs_ru/canon/architecture/modules/architecture_module_roles.md | — |  |
| `find_documents` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `forward_email` | docs_ru/canon/architecture/modules/architecture_module_mail.md | — |  |
| `generate_barcode` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `generate_qr` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `get_agent_role` | docs_ru/canon/architecture/modules/architecture_module_roles.md | — |  |
| `get_alive_parent_id` | docs_ru/canon/architecture/modules/architecture_module_basic_tools.md | — |  |
| `get_directory_info` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `get_file_encoding` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `get_file_info` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `get_markdown_toc` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `get_metadata` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `get_net_status` | docs_ru/canon/architecture/modules/architecture_module_net.md | — |  |
| `get_object_info` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `get_resource_status` | docs_ru/canon/architecture/modules/architecture_module_resource_locks.md | — |  |
| `get_role` | docs_ru/canon/architecture/modules/architecture_module_roles.md | — |  |
| `get_scene_info` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `get_viewport_screenshot` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `get_virtual_disk_info` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `graph_add_edge` | docs_ru/canon/architecture/modules/architecture_module_graphs.md | — |  |
| `graph_remove_edge` | docs_ru/canon/architecture/modules/architecture_module_graphs.md | — |  |
| `group_objects` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `gzip` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `image_adjust_color` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image_animate` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image_caption` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image_create_canvas` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image_crop` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image_crop_multi` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image_curves` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image_draw_arc` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image_draw_ellipse` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image_draw_line` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image_draw_polygon` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image_draw_rectangle` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image_draw_shape` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image_draw_text` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image_frames` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image_info` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image_paste` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image_render_chart` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image_render_diagram` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image_render_vector` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image_resize` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image_rotate` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image_sample_colors` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image_to_ascii` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `image_watermark` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `import_model` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `insert_into_document` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `insert_into_file` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `insert_svg` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `inset_faces` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `interroom_find_activities` | docs_ru/canon/architecture/modules/architecture_module_interroom.md | — |  |
| `interroom_move_message` | docs_ru/canon/architecture/modules/architecture_module_interroom.md | — |  |
| `interroom_read_feed` | docs_ru/canon/architecture/modules/architecture_module_interroom.md | — |  |
| `interroom_read_message` | docs_ru/canon/architecture/modules/architecture_module_interroom.md | — |  |
| `interroom_request` | docs_ru/canon/architecture/modules/architecture_module_interroom.md | — |  |
| `interroom_search_feed` | docs_ru/canon/architecture/modules/architecture_module_interroom.md | — |  |
| `join_objects` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `kill_my_process` | docs_ru/canon/architecture/modules/architecture_module_process_manager.md | — |  |
| `kill_my_process_tree` | docs_ru/canon/architecture/modules/architecture_module_process_manager.md | — |  |
| `kill_process` | docs_ru/canon/architecture/modules/architecture_module_process_manager.md | — |  |
| `kill_process_tree` | docs_ru/canon/architecture/modules/architecture_module_process_manager.md | — |  |
| `launch_gui` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `launch_mcp_server` | docs_ru/canon/architecture/modules/architecture_module_mcp_server.md | — |  |
| `libreoffice` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `list_db_connections` | docs_ru/canon/architecture/modules/architecture_module_external_db.md | — |  |
| `list_db_tables` | docs_ru/canon/architecture/modules/architecture_module_external_db.md | — |  |
| `list_descendants` | docs_ru/canon/architecture/modules/architecture_module_basic_tools.md | — |  |
| `list_devices` | docs_ru/canon/architecture/modules/architecture_module_peripherals.md | — |  |
| `list_dir` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `list_engines` | docs_ru/canon/architecture/modules/architecture_module_local_engines.md | — |  |
| `list_models` | docs_ru/canon/architecture/modules/architecture_module_local_models.md | — |  |
| `list_my_processes` | docs_ru/canon/architecture/modules/architecture_module_process_manager.md | — |  |
| `list_packages` | docs_ru/canon/architecture/modules/architecture_module_python_scripts.md, docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md | — |  |
| `list_processes` | docs_ru/canon/architecture/modules/architecture_module_process_manager.md | — |  |
| `list_resources` | docs_ru/canon/architecture/modules/architecture_module_resource_locks.md | — |  |
| `list_roles` | docs_ru/canon/architecture/modules/architecture_module_roles.md | — |  |
| `list_skills` | docs_ru/canon/architecture/modules/architecture_module_skills.md | — |  |
| `list_tables` | docs_ru/canon/architecture/modules/architecture_module_local_db.md | — |  |
| `list_virtual_disks` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `listen_audio` | docs_ru/canon/architecture/modules/architecture_module_peripherals.md | — |  |
| `load_older` | docs_ru/canon/architecture/modules/architecture_module_mail.md | — |  |
| `load_skill` | docs_ru/canon/architecture/modules/architecture_module_skills.md | — |  |
| `load_skill_for` | docs_ru/canon/architecture/modules/architecture_module_skills.md | — |  |
| `mail_mirror` | docs_ru/canon/architecture/modules/architecture_module_mail.md | — |  |
| `mark_email` | docs_ru/canon/architecture/modules/architecture_module_mail.md | — |  |
| `markitdown` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `merge_pdf` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `merge_scenes` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `mesh_cleanup` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `modify_global_disk` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `modify_object` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `modify_virtual_disk` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `mount_virtual_disk` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `move_email` | docs_ru/canon/architecture/modules/architecture_module_mail.md | — |  |
| `move_file` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `move_vertices` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `open` | docs_ru/canon/architecture/modules/architecture_module_universal_access.md | — |  |
| `pandoc` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `pdfimages` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `pdfinfo` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `pdftocairo` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `pdftoppm` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `pdftotext` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `pdfunite` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `play_audio` | docs_ru/canon/architecture/modules/architecture_module_peripherals.md | — |  |
| `plot_3d` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `plot_chart` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `plot_stat` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `print` | docs_ru/canon/architecture/modules/architecture_module_peripherals.md | — |  |
| `qrencode` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `query_db` | docs_ru/canon/architecture/modules/architecture_module_external_db.md | — |  |
| `re_check_syntax` | docs_ru/canon/architecture/modules/architecture_module_typhon_light.md | — |  |
| `re_extract_groups` | docs_ru/canon/architecture/modules/architecture_module_typhon_light.md | — |  |
| `re_filter_lines` | docs_ru/canon/architecture/modules/architecture_module_typhon_light.md | — |  |
| `re_finditer` | docs_ru/canon/architecture/modules/architecture_module_typhon_light.md | — |  |
| `re_fullmatch` | docs_ru/canon/architecture/modules/architecture_module_typhon_light.md | — |  |
| `re_multipattern_search` | docs_ru/canon/architecture/modules/architecture_module_typhon_light.md | — |  |
| `re_search` | docs_ru/canon/architecture/modules/architecture_module_typhon_light.md | — |  |
| `re_split` | docs_ru/canon/architecture/modules/architecture_module_typhon_light.md | — |  |
| `re_sub` | docs_ru/canon/architecture/modules/architecture_module_typhon_light.md | — |  |
| `re_transform_format` | docs_ru/canon/architecture/modules/architecture_module_typhon_light.md | — |  |
| `re_validate_extract` | docs_ru/canon/architecture/modules/architecture_module_typhon_light.md | — |  |
| `read_binary_file` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `read_document` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `read_email` | docs_ru/canon/architecture/modules/architecture_module_mail.md | — |  |
| `read_file` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `read_file_lines` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `read_file_part` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `read_markdown_section` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `read_multiple_files` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `read_qr` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `read_query` | docs_ru/canon/architecture/modules/architecture_module_local_db.md | — |  |
| `read_settings` | docs_ru/canon/architecture/modules/architecture_module_basic_tools.md | — |  |
| `recording_info` | docs_ru/canon/architecture/modules/architecture_module_recorder.md | — |  |
| `recording_start` | docs_ru/canon/architecture/modules/architecture_module_recorder.md | — |  |
| `remove_role` | docs_ru/canon/architecture/modules/architecture_module_roles.md | — |  |
| `render_ascii` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `render_formula` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `render_page` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `render_pages` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `render_pages_overview` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `render_preview` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `render_scene` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `reply_email` | docs_ru/canon/architecture/modules/architecture_module_mail.md | — |  |
| `revoke_role` | docs_ru/canon/architecture/modules/architecture_module_roles.md | — |  |
| `run_in_background` | docs_ru/canon/architecture/modules/architecture_module_basic_tools.md | — |  |
| `run_process` | docs_ru/canon/architecture/modules/architecture_module_shell_commands.md | — |  |
| `run_python` | docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md | — |  |
| `run_python_file` | docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md | — |  |
| `run_python_full` | docs_ru/canon/architecture/modules/architecture_module_python_scripts.md | — |  |
| `run_shell_command` | docs_ru/canon/architecture/modules/architecture_module_safe_shell.md | — |  |
| `run_shell_command_full` | docs_ru/canon/architecture/modules/architecture_module_shell_commands.md | — |  |
| `scan_document` | docs_ru/canon/architecture/modules/architecture_module_peripherals.md | — |  |
| `scene_check_settings` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `scene_new` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `search_binary_file` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `search_document` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `search_feed` | docs_ru/canon/architecture/modules/architecture_module_basic_tools.md | — |  |
| `search_files` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `search_mail` | docs_ru/canon/architecture/modules/architecture_module_mail.md | — |  |
| `search_models` | docs_ru/canon/architecture/modules/architecture_module_local_models.md | — |  |
| `search_recording` | docs_ru/canon/architecture/modules/architecture_module_recorder.md | — |  |
| `select_edges_by_angle` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `send_email` | docs_ru/canon/architecture/modules/architecture_module_mail.md | — |  |
| `send_message` | docs_ru/canon/architecture/modules/architecture_module_basic_tools.md | — |  |
| `send_message_interroom` | docs_ru/canon/architecture/modules/architecture_module_basic_tools.md | — |  |
| `send_to_all` | docs_ru/canon/architecture/modules/architecture_module_basic_tools.md | — |  |
| `set_active_camera` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `set_affinity` | docs_ru/canon/architecture/modules/architecture_module_process_manager.md | — |  |
| `set_material` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `set_material_nodes` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `set_my_name` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `set_priority` | docs_ru/canon/architecture/modules/architecture_module_process_manager.md | — |  |
| `set_role` | docs_ru/canon/architecture/modules/architecture_module_roles.md | — |  |
| `set_texture` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `set_world` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `tar` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `tool_room` | docs_ru/canon/architecture/modules/architecture_module_basic_tools.md | — |  |
| `unrar` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `update_engine` | docs_ru/canon/architecture/modules/architecture_module_local_engines.md | — |  |
| `update_model` | docs_ru/canon/architecture/modules/architecture_module_local_models.md | — |  |
| `video_audio_text` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `video_extract_audio` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `video_frame` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `video_frames` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `video_info` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `video_storyboard` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `video_subtitles` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `view_recording` | docs_ru/canon/architecture/modules/architecture_module_recorder.md | — |  |
| `wait_activity` | docs_ru/canon/architecture/modules/architecture_module_basic_tools.md | — |  |
| `web_search` | docs_ru/canon/architecture/modules/architecture_module_search.md | — |  |
| `write_binary_file` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `write_file` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `write_query` | docs_ru/canon/architecture/modules/architecture_module_local_db.md | — |  |
| `write_secret_setting` | docs_ru/canon/architecture/modules/architecture_module_basic_tools.md | — |  |
| `write_settings` | docs_ru/canon/architecture/modules/architecture_module_basic_tools.md | — |  |
| `zbarimg` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `zint` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `zip` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |

## События смысловые

_постфикс скоупа — руками, каталог `events_catalog_scopes.md`_

| Имя | Док | Код | Примечание |
|---|---|---|---|
| `act_protocol_error_non_atomic` | docs_ru/canon/architecture/kernel/architecture_050_events.md, docs_ru/dev/events_catalog_scopes.md | — |  |
| `act_run_after_non_atomic` | docs_ru/canon/architecture/kernel/architecture_050_events.md, docs_ru/dev/events_catalog_scopes.md | — |  |
| `act_run_before_non_atomic` | docs_ru/canon/architecture/kernel/architecture_050_events.md, docs_ru/dev/events_catalog_scopes.md | — |  |
| `all_modules_loaded_atomic` | docs_ru/canon/architecture/kernel/architecture_050_events.md, docs_ru/dev/events_catalog_scopes.md | — |  |
| `async_act_cancel_after_non_atomic` | docs_ru/canon/architecture/kernel/architecture_050_events.md, docs_ru/dev/events_catalog_scopes.md | — |  |
| `async_act_cancel_before_non_atomic` | docs_ru/canon/architecture/kernel/architecture_050_events.md, docs_ru/dev/events_catalog_scopes.md | — |  |
| `async_act_run_after_non_atomic` | docs_ru/canon/architecture/kernel/architecture_050_events.md, docs_ru/dev/events_catalog_scopes.md | — |  |
| `async_act_run_before_non_atomic` | docs_ru/canon/architecture/kernel/architecture_050_events.md, docs_ru/dev/events_catalog_scopes.md | — |  |
| `atomic_act_run_after_atomic` | docs_ru/canon/architecture/kernel/architecture_050_events.md, docs_ru/dev/events_catalog_scopes.md | — |  |
| `atomic_act_run_before_atomic` | docs_ru/canon/architecture/kernel/architecture_050_events.md, docs_ru/dev/events_catalog_scopes.md | — |  |
| `broadcast_arrived_atomic` | docs_ru/canon/architecture/kernel/architecture_050_events.md, docs_ru/dev/events_catalog_scopes.md | — |  |
| `capture_context_creating_atomic` | docs_ru/canon/architecture/kernel/architecture_050_events.md, docs_ru/dev/events_catalog_scopes.md | — |  |
| `config_changed_atomic` | docs_ru/dev/events_catalog_scopes.md | — |  |
| `config_changing_atomic` | docs_ru/dev/events_catalog_scopes.md | — |  |
| `error_raised_atomic` | docs_ru/canon/architecture/kernel/architecture_050_events.md | — |  |
| `error_raised_non_atomic` | docs_ru/canon/architecture/kernel/architecture_050_events.md | — |  |
| `error_reported_atomic` | docs_ru/dev/events_catalog_scopes.md | — |  |
| `error_reported_non_atomic` | docs_ru/dev/events_catalog_scopes.md | — |  |
| `frame_captured_atomic` | docs_ru/canon/architecture/kernel/architecture_050_events.md, docs_ru/dev/events_catalog_scopes.md | — |  |
| `frame_collected_atomic` | docs_ru/canon/architecture/kernel/architecture_050_events.md, docs_ru/dev/events_catalog_scopes.md | — |  |
| `frame_released_non_atomic` | docs_ru/canon/architecture/kernel/architecture_050_events.md, docs_ru/dev/events_catalog_scopes.md | — |  |
| `global_var_changed_non_atomic` | docs_ru/canon/architecture/kernel/architecture_050_events.md, docs_ru/dev/events_catalog_scopes.md | — |  |
| `global_var_read_non_atomic` | docs_ru/canon/architecture/kernel/architecture_050_events.md, docs_ru/dev/events_catalog_scopes.md | — |  |
| `module_loaded_atomic` | docs_ru/canon/architecture/kernel/architecture_050_events.md, docs_ru/dev/events_catalog_scopes.md | — |  |
| `module_loading_atomic` | docs_ru/canon/architecture/kernel/architecture_050_events.md, docs_ru/dev/events_catalog_scopes.md | — |  |
| `module_settings_changed_atomic` | docs_ru/dev/events_catalog_scopes.md | — |  |
| `module_unloaded_atomic` | docs_ru/canon/architecture/kernel/architecture_050_events.md, docs_ru/dev/events_catalog_scopes.md | — |  |
| `module_unloading_atomic` | docs_ru/canon/architecture/kernel/architecture_050_events.md, docs_ru/dev/events_catalog_scopes.md | — |  |
| `snapshot_loaded_atomic` | docs_ru/canon/architecture/kernel/architecture_050_events.md, docs_ru/dev/events_catalog_scopes.md | — |  |
| `snapshot_loading_atomic` | docs_ru/canon/architecture/kernel/architecture_050_events.md, docs_ru/dev/events_catalog_scopes.md | — |  |
| `system_shutting_down_atomic` | docs_ru/canon/architecture/kernel/architecture_050_events.md, docs_ru/dev/events_catalog_scopes.md | — |  |
| `tool_activity_finished_atomic` | docs_ru/canon/architecture/kernel/architecture_050_events.md, docs_ru/dev/events_catalog_scopes.md | — |  |
| `tool_activity_restoring_atomic` | docs_ru/dev/events_catalog_scopes.md | — |  |
| `tool_body_finished_after_delete_atomic` | docs_ru/canon/architecture/kernel/architecture_050_events.md, docs_ru/dev/events_catalog_scopes.md | — |  |
| `worker_acquired_non_atomic` | docs_ru/dev/events_catalog_scopes.md | — |  |
| `worker_died_non_atomic` | docs_ru/dev/events_catalog_scopes.md | — |  |
| `worker_discarded_non_atomic` | docs_ru/dev/events_catalog_scopes.md | — |  |
| `worker_released_non_atomic` | docs_ru/dev/events_catalog_scopes.md | — |  |
| `worker_started_non_atomic` | docs_ru/dev/events_catalog_scopes.md | — |  |
| `worker_stopped_non_atomic` | docs_ru/dev/events_catalog_scopes.md | — |  |
| `worker_task_finished_non_atomic` | docs_ru/dev/events_catalog_scopes.md | — |  |
| `worker_task_started_non_atomic` | docs_ru/dev/events_catalog_scopes.md | — |  |
| `world_paused_atomic` | docs_ru/dev/events_catalog_scopes.md | — |  |
| `world_resumed_atomic` | docs_ru/dev/events_catalog_scopes.md | — |  |

## События производные

_выводятся из мутирующих операций ядра_

| Имя | Док | Код | Примечание |
|---|---|---|---|
| `after_kernel_add_message_atomic` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — | выведено из kernel_add_message_atomic |
| `after_kernel_add_message_if_absent_atomic` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — | выведено из kernel_add_message_if_absent_atomic |
| `after_kernel_add_multi_messages_atomic` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — | выведено из kernel_add_multi_messages_atomic |
| `after_kernel_add_tool_call_message_atomic` | — | — | выведено из kernel_add_tool_call_message_atomic |
| `after_kernel_add_universe_message_atomic` | — | — | выведено из kernel_add_universe_message_atomic |
| `after_kernel_change_message_meta_atomic` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md, docs_ru/canon/architecture/modules/architecture_module_recognizer.md | — |  |
| `after_kernel_clear_world_atomic` | — | — | выведено из kernel_clear_world_atomic |
| `after_kernel_clear_world_long_atomic` | — | — | выведено из kernel_clear_world_long_atomic |
| `after_kernel_concatenate_text_chunks_atomic` | docs_ru/dev/events_catalog_scopes.md | — |  |
| `after_kernel_create_agent_activity_atomic` | docs_ru/canon/architecture/modules/architecture_module_files.md, docs_ru/canon/architecture/modules/architecture_module_roles.md | — | выведено из kernel_create_agent_activity_atomic |
| `after_kernel_create_agent_room_atomic` | docs_ru/canon/architecture/modules/architecture_module_files.md, docs_ru/canon/architecture/modules/architecture_module_inference_effectors.md, docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md, docs_ru/canon/architecture/modules/architecture_module_roles.md | — | выведено из kernel_create_agent_room_atomic |
| `after_kernel_create_base_decoder_non_atomic` | — | — | выведено из kernel_create_base_decoder_non_atomic |
| `after_kernel_create_base_encoder_non_atomic` | — | — | выведено из kernel_create_base_encoder_non_atomic |
| `after_kernel_create_binary_chunk_from_bytes_atomic` | — | — | выведено из kernel_create_binary_chunk_from_bytes_atomic |
| `after_kernel_create_binary_chunk_from_file_async` | — | — | выведено из kernel_create_binary_chunk_from_file_async |
| `after_kernel_create_binary_chunk_from_held_file_async` | — | — | выведено из kernel_create_binary_chunk_from_held_file_async |
| `after_kernel_create_binary_chunk_from_remote_async` | — | — | выведено из kernel_create_binary_chunk_from_remote_async |
| `after_kernel_create_block_from_bytes_atomic` | — | — | выведено из kernel_create_block_from_bytes_atomic |
| `after_kernel_create_block_from_file_async` | — | — | выведено из kernel_create_block_from_file_async |
| `after_kernel_create_block_from_remote_async` | — | — | выведено из kernel_create_block_from_remote_async |
| `after_kernel_create_capture_context_atomic` | — | — | выведено из kernel_create_capture_context_atomic |
| `after_kernel_create_feed_projection_atomic` | — | — | выведено из kernel_create_feed_projection_atomic |
| `after_kernel_create_fs_watcher_atomic` | — | — | выведено из kernel_create_fs_watcher_atomic |
| `after_kernel_create_launched_room_atomic` | docs_ru/canon/architecture/modules/architecture_module_files.md | — | выведено из kernel_create_launched_room_atomic |
| `after_kernel_create_room_async` | — | — | выведено из kernel_create_room_async |
| `after_kernel_create_room_from_snapshot_long_atomic` | — | — | выведено из kernel_create_room_from_snapshot_long_atomic |
| `after_kernel_create_stopwatch_atomic` | — | — | выведено из kernel_create_stopwatch_atomic |
| `after_kernel_create_tool_activity_atomic` | docs_ru/canon/architecture/modules/architecture_module_files.md, docs_ru/canon/architecture/modules/architecture_module_gui.md, docs_ru/canon/architecture/modules/architecture_module_hardware.md, docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md | — | выведено из kernel_create_tool_activity_atomic |
| `after_kernel_create_tool_room_atomic` | docs_ru/canon/architecture/modules/architecture_module_files.md | — | выведено из kernel_create_tool_room_atomic |
| `after_kernel_delete_act_atomic` | — | — | выведено из kernel_delete_act_atomic |
| `after_kernel_delete_activity_async` | — | — | выведено из kernel_delete_activity_async |
| `after_kernel_delete_activity_atomic` | docs_ru/canon/architecture/modules/architecture_module_compress.md, docs_ru/canon/architecture/modules/architecture_module_files.md, docs_ru/canon/architecture/modules/architecture_module_gui.md | — | выведено из kernel_delete_activity_atomic |
| `after_kernel_delete_all_assertions_of_atomic` | — | — | выведено из kernel_delete_all_assertions_of_atomic |
| `after_kernel_delete_all_effectors_of_atomic` | — | — | выведено из kernel_delete_all_effectors_of_atomic |
| `after_kernel_delete_assertion_atomic` | — | — | выведено из kernel_delete_assertion_atomic |
| `after_kernel_delete_effector_async` | — | — | выведено из kernel_delete_effector_async |
| `after_kernel_delete_effector_atomic` | — | — | выведено из kernel_delete_effector_atomic |
| `after_kernel_delete_event_kind_atomic` | — | — | выведено из kernel_delete_event_kind_atomic |
| `after_kernel_delete_protected_setting_non_atomic` | — | — | выведено из kernel_delete_protected_setting_non_atomic |
| `after_kernel_delete_room_contents_atomic` | — | — | выведено из kernel_delete_room_contents_atomic |
| `after_kernel_delete_room_contents_long_atomic` | — | — | выведено из kernel_delete_room_contents_long_atomic |
| `after_kernel_delete_room_long_atomic` | docs_ru/canon/architecture/modules/architecture_module_files.md | — | выведено из kernel_delete_room_long_atomic |
| `after_kernel_delete_tool_async` | — | — | выведено из kernel_delete_tool_async |
| `after_kernel_delete_tool_atomic` | — | — | выведено из kernel_delete_tool_atomic |
| `after_kernel_global_set_atomic` | docs_ru/canon/architecture/modules/architecture_module_process_manager.md, docs_ru/canon/architecture/modules/architecture_module_safe_shell.md | — |  |
| `after_kernel_insert_chunk_at_atomic` | — | — | выведено из kernel_insert_chunk_at_atomic |
| `after_kernel_insert_message_after_atomic` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — | выведено из kernel_insert_message_after_atomic |
| `after_kernel_insert_message_at_atomic` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — | выведено из kernel_insert_message_at_atomic |
| `after_kernel_load_module_async` | docs_ru/canon/architecture/modules/architecture_module_safe_shell.md | — |  |
| `after_kernel_load_modules_non_atomic` | — | — | выведено из kernel_load_modules_non_atomic |
| `after_kernel_load_yaml_document_non_atomic` | — | — | выведено из kernel_load_yaml_document_non_atomic |
| `after_kernel_load_yaml_non_atomic` | — | — | выведено из kernel_load_yaml_non_atomic |
| `after_kernel_register_act_atomic` | docs_ru/canon/architecture/kernel/architecture_041_external_acts.md | — | выведено из kernel_register_act_atomic |
| `after_kernel_register_agent_room_tool_atomic` | — | — | выведено из kernel_register_agent_room_tool_atomic |
| `after_kernel_register_agent_room_tool_non_atomic` | — | — | выведено из kernel_register_agent_room_tool_non_atomic |
| `after_kernel_register_assertion_atomic` | docs_ru/canon/architecture/modules/architecture_module_hardware.md | — | выведено из kernel_register_assertion_atomic |
| `after_kernel_register_cold_block_atomic` | — | — | выведено из kernel_register_cold_block_atomic |
| `after_kernel_register_effector_atomic` | — | — | выведено из kernel_register_effector_atomic |
| `after_kernel_register_event_kind_atomic` | — | — | выведено из kernel_register_event_kind_atomic |
| `after_kernel_register_link_block_atomic` | — | — | выведено из kernel_register_link_block_atomic |
| `after_kernel_register_public_function_atomic` | — | — | выведено из kernel_register_public_function_atomic |
| `after_kernel_register_remote_block_atomic` | — | — | выведено из kernel_register_remote_block_atomic |
| `after_kernel_register_request_handler_atomic` | — | — | выведено из kernel_register_request_handler_atomic |
| `after_kernel_register_simple_tool_atomic` | — | — | выведено из kernel_register_simple_tool_atomic |
| `after_kernel_register_structure_kind_non_atomic` | — | — | выведено из kernel_register_structure_kind_non_atomic |
| `after_kernel_register_tool_atomic` | docs_ru/canon/architecture/modules/architecture_module_hardware.md | — | выведено из kernel_register_tool_atomic |
| `after_kernel_register_tool_non_atomic` | — | — | выведено из kernel_register_tool_non_atomic |
| `after_kernel_register_tool_room_tool_atomic` | — | — | выведено из kernel_register_tool_room_tool_atomic |
| `after_kernel_remove_chunk_atomic` | — | — | выведено из kernel_remove_chunk_atomic |
| `after_kernel_remove_message_atomic` | — | — | выведено из kernel_remove_message_atomic |
| `after_kernel_replace_feed_range_atomic` | — | — | выведено из kernel_replace_feed_range_atomic |
| `after_kernel_replace_message_content_atomic` | — | — | выведено из kernel_replace_message_content_atomic |
| `after_kernel_replace_messages_by_indexes_atomic` | — | — | выведено из kernel_replace_messages_by_indexes_atomic |
| `after_kernel_replace_messages_by_meta_atomic` | — | — | выведено из kernel_replace_messages_by_meta_atomic |
| `after_kernel_replace_mirror_feed_atomic` | — | — | выведено из kernel_replace_mirror_feed_atomic |
| `after_kernel_replace_or_add_message_atomic` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — | выведено из kernel_replace_or_add_message_atomic |
| `after_kernel_replace_settings_atomic` | — | — | выведено из kernel_replace_settings_atomic |
| `after_kernel_set_global_variable_atomic` | — | — | выведено из kernel_set_global_variable_atomic |
| `after_kernel_set_main_room_atomic` | — | — | выведено из kernel_set_main_room_atomic |
| `after_kernel_set_protected_setting_non_atomic` | — | — | выведено из kernel_set_protected_setting_non_atomic |
| `after_kernel_set_settings_secret_async` | — | — | выведено из kernel_set_settings_secret_async |
| `after_kernel_set_snapshot_long_atomic` | — | — | выведено из kernel_set_snapshot_long_atomic |
| `after_kernel_set_tool_enabled_atomic` | — | — | выведено из kernel_set_tool_enabled_atomic |
| `after_kernel_shadow_act_atomic` | — | — | выведено из kernel_shadow_act_atomic |
| `after_kernel_unload_module_async` | docs_ru/canon/architecture/modules/architecture_module_safe_shell.md | — | выведено из kernel_unload_module_async |
| `after_kernel_unregister_public_function_atomic` | — | — | выведено из kernel_unregister_public_function_atomic |
| `after_kernel_unregister_request_handler_atomic` | — | — | выведено из kernel_unregister_request_handler_atomic |
| `after_kernel_unshadow_act_atomic` | — | — | выведено из kernel_unshadow_act_atomic |
| `after_kernel_unshadow_all_of_atomic` | — | — | выведено из kernel_unshadow_all_of_atomic |
| `after_kernel_update_module_settings_async` | — | — | выведено из kernel_update_module_settings_async |
| `after_kernel_update_tool_atomic` | — | — | выведено из kernel_update_tool_atomic |
| `before_kernel_add_message_atomic` | — | — | выведено из kernel_add_message_atomic |
| `before_kernel_add_message_if_absent_atomic` | — | — | выведено из kernel_add_message_if_absent_atomic |
| `before_kernel_add_multi_messages_atomic` | — | — | выведено из kernel_add_multi_messages_atomic |
| `before_kernel_add_tool_call_message_atomic` | — | — | выведено из kernel_add_tool_call_message_atomic |
| `before_kernel_add_universe_message_atomic` | — | — | выведено из kernel_add_universe_message_atomic |
| `before_kernel_clear_world_atomic` | — | — | выведено из kernel_clear_world_atomic |
| `before_kernel_clear_world_long_atomic` | — | — | выведено из kernel_clear_world_long_atomic |
| `before_kernel_concatenate_text_chunks_atomic` | docs_ru/dev/events_catalog_scopes.md | — |  |
| `before_kernel_create_agent_activity_atomic` | — | — | выведено из kernel_create_agent_activity_atomic |
| `before_kernel_create_agent_room_atomic` | — | — | выведено из kernel_create_agent_room_atomic |
| `before_kernel_create_base_decoder_non_atomic` | — | — | выведено из kernel_create_base_decoder_non_atomic |
| `before_kernel_create_base_encoder_non_atomic` | — | — | выведено из kernel_create_base_encoder_non_atomic |
| `before_kernel_create_binary_chunk_from_bytes_atomic` | — | — | выведено из kernel_create_binary_chunk_from_bytes_atomic |
| `before_kernel_create_binary_chunk_from_file_async` | — | — | выведено из kernel_create_binary_chunk_from_file_async |
| `before_kernel_create_binary_chunk_from_held_file_async` | — | — | выведено из kernel_create_binary_chunk_from_held_file_async |
| `before_kernel_create_binary_chunk_from_remote_async` | — | — | выведено из kernel_create_binary_chunk_from_remote_async |
| `before_kernel_create_block_from_bytes_atomic` | — | — | выведено из kernel_create_block_from_bytes_atomic |
| `before_kernel_create_block_from_file_async` | — | — | выведено из kernel_create_block_from_file_async |
| `before_kernel_create_block_from_remote_async` | — | — | выведено из kernel_create_block_from_remote_async |
| `before_kernel_create_capture_context_atomic` | — | — | выведено из kernel_create_capture_context_atomic |
| `before_kernel_create_feed_projection_atomic` | — | — | выведено из kernel_create_feed_projection_atomic |
| `before_kernel_create_fs_watcher_atomic` | — | — | выведено из kernel_create_fs_watcher_atomic |
| `before_kernel_create_launched_room_atomic` | — | — | выведено из kernel_create_launched_room_atomic |
| `before_kernel_create_room_async` | — | — | выведено из kernel_create_room_async |
| `before_kernel_create_room_from_snapshot_long_atomic` | — | — | выведено из kernel_create_room_from_snapshot_long_atomic |
| `before_kernel_create_stopwatch_atomic` | — | — | выведено из kernel_create_stopwatch_atomic |
| `before_kernel_create_tool_activity_atomic` | docs_ru/canon/architecture/modules/architecture_module_compress.md, docs_ru/canon/architecture/modules/architecture_module_hardware.md | — | выведено из kernel_create_tool_activity_atomic |
| `before_kernel_create_tool_room_atomic` | — | — | выведено из kernel_create_tool_room_atomic |
| `before_kernel_delete_act_atomic` | — | — | выведено из kernel_delete_act_atomic |
| `before_kernel_delete_activity_async` | — | — | выведено из kernel_delete_activity_async |
| `before_kernel_delete_activity_atomic` | docs_ru/canon/architecture/modules/architecture_module_basic_tools.md, docs_ru/canon/architecture/modules/architecture_module_forwarding.md, docs_ru/canon/architecture/modules/architecture_module_inference.md, docs_ru/canon/architecture/modules/architecture_module_loop_guard.md, docs_ru/canon/architecture/modules/architecture_module_recognizer.md | — | выведено из kernel_delete_activity_atomic |
| `before_kernel_delete_all_assertions_of_atomic` | — | — | выведено из kernel_delete_all_assertions_of_atomic |
| `before_kernel_delete_all_effectors_of_atomic` | — | — | выведено из kernel_delete_all_effectors_of_atomic |
| `before_kernel_delete_assertion_atomic` | — | — | выведено из kernel_delete_assertion_atomic |
| `before_kernel_delete_effector_async` | — | — | выведено из kernel_delete_effector_async |
| `before_kernel_delete_effector_atomic` | — | — | выведено из kernel_delete_effector_atomic |
| `before_kernel_delete_event_kind_atomic` | — | — | выведено из kernel_delete_event_kind_atomic |
| `before_kernel_delete_protected_setting_non_atomic` | — | — | выведено из kernel_delete_protected_setting_non_atomic |
| `before_kernel_delete_room_contents_atomic` | — | — | выведено из kernel_delete_room_contents_atomic |
| `before_kernel_delete_room_contents_long_atomic` | — | — | выведено из kernel_delete_room_contents_long_atomic |
| `before_kernel_delete_room_long_atomic` | docs_ru/canon/architecture/modules/architecture_module_files.md | — | выведено из kernel_delete_room_long_atomic |
| `before_kernel_delete_tool_async` | — | — | выведено из kernel_delete_tool_async |
| `before_kernel_delete_tool_atomic` | — | — | выведено из kernel_delete_tool_atomic |
| `before_kernel_insert_chunk_at_atomic` | — | — | выведено из kernel_insert_chunk_at_atomic |
| `before_kernel_insert_message_after_atomic` | — | — | выведено из kernel_insert_message_after_atomic |
| `before_kernel_insert_message_at_atomic` | — | — | выведено из kernel_insert_message_at_atomic |
| `before_kernel_load_modules_non_atomic` | — | — | выведено из kernel_load_modules_non_atomic |
| `before_kernel_load_yaml_document_non_atomic` | — | — | выведено из kernel_load_yaml_document_non_atomic |
| `before_kernel_load_yaml_non_atomic` | — | — | выведено из kernel_load_yaml_non_atomic |
| `before_kernel_register_act_atomic` | docs_ru/canon/architecture/kernel/architecture_041_external_acts.md | — | выведено из kernel_register_act_atomic |
| `before_kernel_register_agent_room_tool_atomic` | — | — | выведено из kernel_register_agent_room_tool_atomic |
| `before_kernel_register_agent_room_tool_non_atomic` | — | — | выведено из kernel_register_agent_room_tool_non_atomic |
| `before_kernel_register_assertion_atomic` | docs_ru/canon/architecture/modules/architecture_module_hardware.md | — | выведено из kernel_register_assertion_atomic |
| `before_kernel_register_cold_block_atomic` | — | — | выведено из kernel_register_cold_block_atomic |
| `before_kernel_register_effector_atomic` | — | — | выведено из kernel_register_effector_atomic |
| `before_kernel_register_event_kind_atomic` | — | — | выведено из kernel_register_event_kind_atomic |
| `before_kernel_register_link_block_atomic` | — | — | выведено из kernel_register_link_block_atomic |
| `before_kernel_register_public_function_atomic` | — | — | выведено из kernel_register_public_function_atomic |
| `before_kernel_register_remote_block_atomic` | — | — | выведено из kernel_register_remote_block_atomic |
| `before_kernel_register_request_handler_atomic` | — | — | выведено из kernel_register_request_handler_atomic |
| `before_kernel_register_simple_tool_atomic` | — | — | выведено из kernel_register_simple_tool_atomic |
| `before_kernel_register_structure_kind_non_atomic` | — | — | выведено из kernel_register_structure_kind_non_atomic |
| `before_kernel_register_tool_atomic` | docs_ru/canon/architecture/modules/architecture_module_hardware.md | — | выведено из kernel_register_tool_atomic |
| `before_kernel_register_tool_non_atomic` | — | — | выведено из kernel_register_tool_non_atomic |
| `before_kernel_register_tool_room_tool_atomic` | — | — | выведено из kernel_register_tool_room_tool_atomic |
| `before_kernel_remove_chunk_atomic` | — | — | выведено из kernel_remove_chunk_atomic |
| `before_kernel_remove_message_atomic` | — | — | выведено из kernel_remove_message_atomic |
| `before_kernel_replace_feed_range_atomic` | — | — | выведено из kernel_replace_feed_range_atomic |
| `before_kernel_replace_message_content_atomic` | — | — | выведено из kernel_replace_message_content_atomic |
| `before_kernel_replace_messages_by_indexes_atomic` | — | — | выведено из kernel_replace_messages_by_indexes_atomic |
| `before_kernel_replace_messages_by_meta_atomic` | — | — | выведено из kernel_replace_messages_by_meta_atomic |
| `before_kernel_replace_mirror_feed_atomic` | — | — | выведено из kernel_replace_mirror_feed_atomic |
| `before_kernel_replace_or_add_message_atomic` | — | — | выведено из kernel_replace_or_add_message_atomic |
| `before_kernel_replace_settings_atomic` | — | — | выведено из kernel_replace_settings_atomic |
| `before_kernel_set_global_variable_atomic` | — | — | выведено из kernel_set_global_variable_atomic |
| `before_kernel_set_main_room_atomic` | — | — | выведено из kernel_set_main_room_atomic |
| `before_kernel_set_protected_setting_non_atomic` | — | — | выведено из kernel_set_protected_setting_non_atomic |
| `before_kernel_set_settings_secret_async` | — | — | выведено из kernel_set_settings_secret_async |
| `before_kernel_set_snapshot_long_atomic` | — | — | выведено из kernel_set_snapshot_long_atomic |
| `before_kernel_set_tool_enabled_atomic` | — | — | выведено из kernel_set_tool_enabled_atomic |
| `before_kernel_shadow_act_atomic` | — | — | выведено из kernel_shadow_act_atomic |
| `before_kernel_unload_module_async` | — | — | выведено из kernel_unload_module_async |
| `before_kernel_unregister_public_function_atomic` | — | — | выведено из kernel_unregister_public_function_atomic |
| `before_kernel_unregister_request_handler_atomic` | — | — | выведено из kernel_unregister_request_handler_atomic |
| `before_kernel_unshadow_act_atomic` | — | — | выведено из kernel_unshadow_act_atomic |
| `before_kernel_unshadow_all_of_atomic` | — | — | выведено из kernel_unshadow_all_of_atomic |
| `before_kernel_update_module_settings_async` | — | — | выведено из kernel_update_module_settings_async |
| `before_kernel_update_tool_atomic` | — | — | выведено из kernel_update_tool_atomic |

## События модулей

_из §16 арх-доков модулей_

| Имя | Док | Код | Примечание |
|---|---|---|---|
| `after_kernel_add_message_atomic` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — | источник §16 (подписка или свой тип — не различается до правки регламента) |
| `after_kernel_add_message_if_absent_atomic` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — | источник §16 (подписка или свой тип — не различается до правки регламента) |
| `after_kernel_add_multi_messages_atomic` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — | источник §16 (подписка или свой тип — не различается до правки регламента) |
| `after_kernel_change_message_meta_atomic` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md, docs_ru/canon/architecture/modules/architecture_module_recognizer.md | — | источник §16 (подписка или свой тип — не различается до правки регламента) |
| `after_kernel_create_agent_activity_atomic` | docs_ru/canon/architecture/modules/architecture_module_files.md | — | источник §16 (подписка или свой тип — не различается до правки регламента) |
| `after_kernel_create_agent_room_atomic` | docs_ru/canon/architecture/modules/architecture_module_files.md, docs_ru/canon/architecture/modules/architecture_module_inference_effectors.md | — | источник §16 (подписка или свой тип — не различается до правки регламента) |
| `after_kernel_create_launched_room_atomic` | docs_ru/canon/architecture/modules/architecture_module_files.md | — | источник §16 (подписка или свой тип — не различается до правки регламента) |
| `after_kernel_create_tool_activity_atomic` | docs_ru/canon/architecture/modules/architecture_module_files.md, docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md | — | источник §16 (подписка или свой тип — не различается до правки регламента) |
| `after_kernel_create_tool_room_atomic` | docs_ru/canon/architecture/modules/architecture_module_files.md | — | источник §16 (подписка или свой тип — не различается до правки регламента) |
| `after_kernel_delete_activity_atomic` | docs_ru/canon/architecture/modules/architecture_module_files.md | — | источник §16 (подписка или свой тип — не различается до правки регламента) |
| `after_kernel_delete_room_long_atomic` | docs_ru/canon/architecture/modules/architecture_module_files.md | — | источник §16 (подписка или свой тип — не различается до правки регламента) |
| `after_kernel_global_set_atomic` | docs_ru/canon/architecture/modules/architecture_module_process_manager.md, docs_ru/canon/architecture/modules/architecture_module_safe_shell.md | — | источник §16 (подписка или свой тип — не различается до правки регламента) |
| `after_kernel_insert_message_after_atomic` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — | источник §16 (подписка или свой тип — не различается до правки регламента) |
| `after_kernel_insert_message_at_atomic` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — | источник §16 (подписка или свой тип — не различается до правки регламента) |
| `after_kernel_load_module_async` | docs_ru/canon/architecture/modules/architecture_module_safe_shell.md | — | источник §16 (подписка или свой тип — не различается до правки регламента) |
| `after_kernel_replace_or_add_message_atomic` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — | источник §16 (подписка или свой тип — не различается до правки регламента) |
| `after_kernel_unload_module_async` | docs_ru/canon/architecture/modules/architecture_module_safe_shell.md | — | источник §16 (подписка или свой тип — не различается до правки регламента) |
| `all_modules_loaded_atomic` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md, docs_ru/canon/architecture/modules/architecture_module_files.md, docs_ru/canon/architecture/modules/architecture_module_idle_guard.md, docs_ru/canon/architecture/modules/architecture_module_inference.md, docs_ru/canon/architecture/modules/architecture_module_python_scripts.md, docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md | — | источник §16 (подписка или свой тип — не различается до правки регламента) |
| `before_kernel_delete_activity_atomic` | docs_ru/canon/architecture/modules/architecture_module_basic_tools.md, docs_ru/canon/architecture/modules/architecture_module_forwarding.md, docs_ru/canon/architecture/modules/architecture_module_inference.md, docs_ru/canon/architecture/modules/architecture_module_loop_guard.md, docs_ru/canon/architecture/modules/architecture_module_recognizer.md | — | источник §16 (подписка или свой тип — не различается до правки регламента) |
| `before_kernel_delete_room_long_atomic` | docs_ru/canon/architecture/modules/architecture_module_files.md | — | источник §16 (подписка или свой тип — не различается до правки регламента) |
| `broadcast_arrived_atomic` | docs_ru/canon/architecture/modules/architecture_module_files.md | — | источник §16 (подписка или свой тип — не различается до правки регламента) |
| `module_settings_changed_atomic` | docs_ru/canon/architecture/modules/architecture_module_loop_guard.md, docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md | — | источник §16 (подписка или свой тип — не различается до правки регламента) |
| `module_unloading_atomic` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — | источник §16 (подписка или свой тип — не различается до правки регламента) |
| `snapshot_loaded_atomic` | docs_ru/canon/architecture/modules/architecture_module_files.md, docs_ru/canon/architecture/modules/architecture_module_idle_guard.md, docs_ru/canon/architecture/modules/architecture_module_inference.md, docs_ru/canon/architecture/modules/architecture_module_inference_effectors.md, docs_ru/canon/architecture/modules/architecture_module_python_scripts.md, docs_ru/canon/architecture/modules/architecture_module_shell_commands.md | — | источник §16 (подписка или свой тип — не различается до правки регламента) |
| `snapshot_loading_atomic` | docs_ru/canon/architecture/modules/architecture_module_idle_guard.md, docs_ru/canon/architecture/modules/architecture_module_loop_guard.md | — | источник §16 (подписка или свой тип — не различается до правки регламента) |
| `tool_activity_finished_atomic` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md, docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md | — | источник §16 (подписка или свой тип — не различается до правки регламента) |
| `tool_activity_restoring_atomic` | docs_ru/canon/architecture/modules/architecture_module_recognizer.md | — | источник §16 (подписка или свой тип — не различается до правки регламента) |
| `world_resumed_atomic` | docs_ru/canon/architecture/modules/architecture_module_inference.md, docs_ru/canon/architecture/modules/architecture_module_python_scripts.md, docs_ru/canon/architecture/modules/architecture_module_shell_commands.md | — | источник §16 (подписка или свой тип — не различается до правки регламента) |

## Ключи меты

_из `concept_120` и §15 арх-доков_

| Имя | Док | Код | Примечание |
|---|---|---|---|
| `archives.extracted_from` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `archives.unsafe_found` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `basic_tools.letter` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `budget.on_behalf_of` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `budget_control.reminder` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `bunny.message_count` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `bunny.token_count` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `clipboard.watcher` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `compress.attachment_caption` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `compress.disable` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `compress.old_chunks` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `compress.old_chunks.info` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `compress.old_chunks.info.source` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `compress.original_attachment` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `compress.provider` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `compress.result_appending` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `compress.result_prompt` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `concept_010_message.md` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `documents.edited_cells` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `documents.generated` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `documents.hidden_found` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `documents.source_page` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `documents.warnings` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `files.draft` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `forwarding.chunk_not_found` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `graphics3d.file_name` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md, docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `graphics3d.manifest` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md, docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `graphics3d.render_engines` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md, docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `graphics3d.report` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md, docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `graphics3d.root` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md, docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `graphics3d.scene_revision` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md, docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `graphics3d.shot` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md, docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `graphics3d.version_root` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md, docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `graphics3d.views_of` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md, docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `graphics3d.warnings` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md, docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `graphs.program` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `gui.color` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `gui.detached` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `gui.function` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `gui.link_to_emitter` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `hint.by` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `hint.declaration` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `hint.of` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `hints.agent` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `hints.room` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `idle_guard.inactivity_expected` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `idle_guard.policy` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `idle_guard.protocol` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `images.frame_bounds` | docs_ru/canon/architecture/modules/architecture_module_images.md, docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `images.raw` | docs_ru/canon/architecture/modules/architecture_module_images.md, docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `images.storyboard_summary` | docs_ru/canon/architecture/modules/architecture_module_images.md, docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `inference.adjust` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `inference.adjust.values` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `inference.author_override` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `inference.call_id` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `inference.disable` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `inference.economy_level` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `inference.field` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `inference.from` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `inference.generation_failed` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `inference.hidden` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `inference.hide_from` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `inference.interrupted` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `inference.logit_bias` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `inference.logit_bias_mode` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `inference.max_tokens_per_answer` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `inference.phase` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `inference.phase_progress` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `inference.provider` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `inference.provider_stamp` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `inference.self_info` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `inference.settings` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `inference.signature` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `inference.speed_history` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `inference.target_model` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `inference.token_receiving` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `inference.usage` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `interroom.reply_to` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `loop_guard.disable` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `loop_guard.incident` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `loop_guard.policy` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `loop_guard.stage` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `mcp.annotations` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `mcp.config` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `mcp.id` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `mcp.jsonrpc` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `mcp.output_schema` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `mcp.prompts` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `mcp.resources` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `mcp.server.name` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `mcp.server.version` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `mcp.tool` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `mcp_tools.progress` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `module.key` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `python_scripts.env_hash` | docs_ru/canon/architecture/modules/architecture_module_python_scripts.md | — |  |
| `python_scripts.isolation` | docs_ru/canon/architecture/modules/architecture_module_python_scripts.md | — |  |
| `recognizer.args` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `recognizer.call_fingerprint` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `recognizer.call_id` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `recognizer.call_index` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `recognizer.confirm_guid` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `recognizer.deferred_checks` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `recognizer.interrupt` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `recognizer.malformed_suspect` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `recognizer.path_pending` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `recognizer.path_read` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `recognizer.path_slot` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `recognizer.process_after_resume` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `recognizer.refused` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `recognizer.remark_debt` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `recognizer.scanned` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `recognizer.tool` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `roles.additional` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `roles.budget_left` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `roles.duplicate_tool_right` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `roles.lod` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `roles.params` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `roles.skill_grant_pack` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `roles.task` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `safe_shell.commands_used` | docs_ru/canon/architecture/modules/architecture_module_safe_shell.md | — |  |
| `safe_shell.exit_code` | docs_ru/canon/architecture/modules/architecture_module_safe_shell.md | — |  |
| `scene.bin` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `shell_commands.exit_code` | docs_ru/canon/architecture/modules/architecture_module_shell_commands.md | — |  |
| `shell_commands.shell` | docs_ru/canon/architecture/modules/architecture_module_shell_commands.md | — |  |
| `skills.lod` | docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `typhon_heavy.stopped_by_guard` | docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md | — |  |
| `video_audio.audio_timeline` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md, docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `video_audio.frame_sample` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md, docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `video_audio.overview_summary` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md, docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `video_audio.pcm` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md, docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `video_audio.silence_stripped` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md, docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `video_audio.spectrogram_summary` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md, docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `video_audio.storyboard_time` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md, docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |
| `video_audio.video_audio_track` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md, docs_ru/canon/concept/kernel/concept_120_meta_keys_registry.md | — |  |

## Настройки

_из §13 арх-доков модулей_

| Имя | Док | Код | Примечание |
|---|---|---|---|
| `accounts.<имя>.autobind` | docs_ru/canon/architecture/modules/architecture_module_messengers.md | — | семейство |
| `accounts.<имя>.params` | docs_ru/canon/architecture/modules/architecture_module_mail.md, docs_ru/canon/architecture/modules/architecture_module_messengers.md | — | семейство |
| `accounts.<имя>.provider` | docs_ru/canon/architecture/modules/architecture_module_mail.md, docs_ru/canon/architecture/modules/architecture_module_messengers.md | — | семейство |
| `actions.send_message` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `actions.send_to_all` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `adaptive.aggregate` | docs_ru/canon/architecture/modules/architecture_module_idle_guard.md | — |  |
| `adaptive.coefficient` | docs_ru/canon/architecture/modules/architecture_module_idle_guard.md | — |  |
| `adaptive.floor_sec` | docs_ru/canon/architecture/modules/architecture_module_idle_guard.md | — |  |
| `adaptive.window_pairs` | docs_ru/canon/architecture/modules/architecture_module_idle_guard.md | — |  |
| `agents.imprint_on_birth` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `agents.tell_self` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `agents.templates.*` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — | семейство |
| `analyzer.max_reasks` | docs_ru/canon/architecture/modules/architecture_module_inference_effectors.md | — |  |
| `announce.defective_mode` | docs_ru/canon/architecture/modules/architecture_module_skills.md | — |  |
| `answer.answer_meta_args` | docs_ru/canon/architecture/modules/architecture_module_recognizer.md | — |  |
| `answer.answer_meta_args_limit` | docs_ru/canon/architecture/modules/architecture_module_recognizer.md | — |  |
| `answer.author_override` | docs_ru/canon/architecture/modules/architecture_module_recognizer.md | — |  |
| `answer.refusal_banks` | docs_ru/canon/architecture/modules/architecture_module_recognizer.md | — |  |
| `ascii_views.cols` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `ascii_views.views` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `ask_user.max_variants_chars` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `ask_user.timeout_s` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `assertions.auto_decode` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `auth.<сервер>` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — | семейство |
| `background.result_group` | docs_ru/canon/architecture/modules/architecture_module_basic_tools.md | — |  |
| `banks.texts` | docs_ru/canon/architecture/modules/architecture_module_idle_guard.md | — |  |
| `behavior.default_file_name` | docs_ru/canon/architecture/modules/architecture_module_download.md | — |  |
| `behavior.replace_policy` | docs_ru/canon/architecture/modules/architecture_module_download.md | — |  |
| `behavior.zero_size_ok` | docs_ru/canon/architecture/modules/architecture_module_download.md | — |  |
| `binary.hash_default` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `binary.max_size` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `binary.probe_size` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `binary.quarantine_threshold` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `binary.search_max_hits` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `browser.language` | docs_ru/canon/architecture/modules/architecture_module_download.md | — |  |
| `browser.profile` | docs_ru/canon/architecture/modules/architecture_module_download.md | — |  |
| `browser.profiles.<имя>.headers` | docs_ru/canon/architecture/modules/architecture_module_download.md | — | семейство |
| `budget.analysis_after_tokens` | docs_ru/canon/architecture/modules/architecture_module_loop_guard.md | — |  |
| `budget.expensive_every_chars` | docs_ru/canon/architecture/modules/architecture_module_loop_guard.md | — |  |
| `budget.max_us_per_chunk` | docs_ru/canon/architecture/modules/architecture_module_loop_guard.md | — |  |
| `cad.sketch_tolerance` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `cancel.grace_ms` | docs_ru/canon/architecture/modules/architecture_module_safe_shell.md | — |  |
| `canonize.max_link_depth` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `canvas.link_len_mul` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `cats.use_workspace_seed` | docs_ru/canon/architecture/modules/architecture_module_loop_guard.md | — |  |
| `channel.launch_params_timeout_sec` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — |  |
| `client.connect_timeout_sec` | docs_ru/canon/architecture/modules/architecture_module_net.md | — |  |
| `client.pool_idle_sec` | docs_ru/canon/architecture/modules/architecture_module_net.md | — |  |
| `client.pool_max_idle_per_host` | docs_ru/canon/architecture/modules/architecture_module_net.md | — |  |
| `client.proxy` | docs_ru/canon/architecture/modules/architecture_module_net.md | — |  |
| `client.request_timeout_sec` | docs_ru/canon/architecture/modules/architecture_module_net.md | — |  |
| `client.stale_retries` | docs_ru/canon/architecture/modules/architecture_module_net.md | — |  |
| `client.tls_alpn` | docs_ru/canon/architecture/modules/architecture_module_net.md | — |  |
| `client.tls_ciphers` | docs_ru/canon/architecture/modules/architecture_module_net.md | — |  |
| `client.wire` | docs_ru/canon/architecture/modules/architecture_module_net.md | — |  |
| `clock.flash` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `clock.format` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `clock.header` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `clock.plate` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `commands.always_available` | docs_ru/canon/architecture/modules/architecture_module_safe_shell.md | — |  |
| `commands.folder` | docs_ru/canon/architecture/modules/architecture_module_safe_shell.md | — |  |
| `compress.canvas_pixels` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `compress.max_images_in_answer` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `compress.max_pixels` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `compress.max_side` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `compress.min_seconds` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `compress.policy_name` | docs_ru/canon/architecture/modules/architecture_module_autocompress.md | — |  |
| `compress.shrink_factor` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `configs.discover` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `configs.file_required.<путь>` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — | семейство |
| `configs.files` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `configs.lift_default` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `configs.watch` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `connections.<имя>.params` | docs_ru/canon/architecture/modules/architecture_module_external_db.md | — | семейство |
| `connections.<имя>.provider` | docs_ru/canon/architecture/modules/architecture_module_external_db.md | — | семейство |
| `content.auto_bytes` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `content.manual_bytes` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `content.window_bytes` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `convert.default_format` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `convert.mp3_bitrate` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `cookies.max_cookie_bytes` | docs_ru/canon/architecture/modules/architecture_module_download.md | — |  |
| `cookies.max_per_domain` | docs_ru/canon/architecture/modules/architecture_module_download.md | — |  |
| `cookies.max_total` | docs_ru/canon/architecture/modules/architecture_module_download.md | — |  |
| `create.default_format` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `create.default_level` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `create.default_method` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `create.max_attachment_bytes` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `create.segments` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `create_agent.empty_max` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `create_agent.empty_task` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `create_agent.role` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `db.busy_timeout_ms` | docs_ru/canon/architecture/modules/architecture_module_local_db.md | — |  |
| `db.default_file` | docs_ru/canon/architecture/modules/architecture_module_local_db.md | — |  |
| `db.wal` | docs_ru/canon/architecture/modules/architecture_module_local_db.md | — |  |
| `deadlock.answer_timeout_sec` | docs_ru/canon/architecture/modules/architecture_module_idle_guard.md | — |  |
| `deadlock.enabled` | docs_ru/canon/architecture/modules/architecture_module_idle_guard.md | — |  |
| `deadlock.llm_parse` | docs_ru/canon/architecture/modules/architecture_module_idle_guard.md | — |  |
| `deadlock.max_graph_depth` | docs_ru/canon/architecture/modules/architecture_module_idle_guard.md | — |  |
| `deadlock.max_open_investigations` | docs_ru/canon/architecture/modules/architecture_module_idle_guard.md | — |  |
| `deadlock.max_participants` | docs_ru/canon/architecture/modules/architecture_module_idle_guard.md | — |  |
| `deadlock.max_probes_per_scan` | docs_ru/canon/architecture/modules/architecture_module_idle_guard.md | — |  |
| `deadlock.max_questions` | docs_ru/canon/architecture/modules/architecture_module_idle_guard.md | — |  |
| `decode.auto_orient` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `decode.max_processes` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `defaults.audio_format` | docs_ru/canon/architecture/modules/architecture_module_peripherals.md | — |  |
| `defaults.camera_device` | docs_ru/canon/architecture/modules/architecture_module_peripherals.md | — |  |
| `defaults.image_format` | docs_ru/canon/architecture/modules/architecture_module_peripherals.md | — |  |
| `derived.<имя>.*` | docs_ru/canon/architecture/modules/architecture_module_budget_control.md | — | семейство |
| `derived.money_auto.enabled` | docs_ru/canon/architecture/modules/architecture_module_budget_control.md | — |  |
| `descriptions.inference_language` | docs_ru/canon/architecture/modules/architecture_module_roles.md | — |  |
| `descriptions.secret_notice` | docs_ru/canon/architecture/modules/architecture_module_roles.md | — |  |
| `detector.allow_aliases` | docs_ru/canon/architecture/modules/architecture_module_recognizer.md | — |  |
| `detector.ask_band` | docs_ru/canon/architecture/modules/architecture_module_recognizer.md | — |  |
| `detector.localizers` | docs_ru/canon/architecture/modules/architecture_module_recognizer.md | — |  |
| `detector.localizers.name_templates` | docs_ru/canon/architecture/modules/architecture_module_recognizer.md | — |  |
| `detector.max_chain_depth` | docs_ru/canon/architecture/modules/architecture_module_recognizer.md | — |  |
| `detector.max_message_size` | docs_ru/canon/architecture/modules/architecture_module_recognizer.md | — |  |
| `detector.max_nesting` | docs_ru/canon/architecture/modules/architecture_module_recognizer.md | — |  |
| `detector.max_steps_per_region` | docs_ru/canon/architecture/modules/architecture_module_recognizer.md | — |  |
| `detector.normalizations` | docs_ru/canon/architecture/modules/architecture_module_recognizer.md | — |  |
| `detector.penalties` | docs_ru/canon/architecture/modules/architecture_module_recognizer.md | — |  |
| `encoding.auto_detect_append` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `encoding.auto_detect_modify` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `encoding.auto_detect_overwrite` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `encoding.auto_detect_read` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `encoding.newline_new` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `encoding.sample_size` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `encoding.write_new` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `engines.<имя>.*` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — | семейство |
| `engines.agent_tools_enabled` | docs_ru/canon/architecture/modules/architecture_module_local_engines.md | — |  |
| `engines.check_interval_hours` | docs_ru/canon/architecture/modules/architecture_module_local_engines.md | — |  |
| `engines.default_apply` | docs_ru/canon/architecture/modules/architecture_module_local_engines.md | — |  |
| `engines.default_engine` | docs_ru/canon/architecture/modules/architecture_module_local_engines.md | — |  |
| `engines.enabled` | docs_ru/canon/architecture/modules/architecture_module_local_engines.md | — |  |
| `engines.pin.<вид>` | docs_ru/canon/architecture/modules/architecture_module_local_engines.md | — | семейство |
| `engines.storage_root` | docs_ru/canon/architecture/modules/architecture_module_local_engines.md | — |  |
| `eof.cancel_timeout` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — |  |
| `eof.cancel_tool` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — |  |
| `eof.demolish_after_cancel` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — |  |
| `eof.demolish_immediately` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — |  |
| `eof.finish_agent` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — |  |
| `extract.default_overwrite` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `extract.max_chunks_per_call` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `facades.extra_dirs` | docs_ru/canon/architecture/modules/architecture_module_python_scripts.md, docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md | — |  |
| `feed.keep_last` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `feed_io.max_edit_bytes` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `feed_io.window_bytes` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `feeds.max_description_chars` | docs_ru/canon/architecture/modules/architecture_module_universal_access.md | — |  |
| `feeds.max_entries` | docs_ru/canon/architecture/modules/architecture_module_universal_access.md | — |  |
| `file.write_buffer_bytes` | docs_ru/canon/architecture/modules/architecture_module_download.md | — |  |
| `filters.query_rules` | docs_ru/canon/architecture/modules/architecture_module_external_db.md, docs_ru/canon/architecture/modules/architecture_module_local_db.md | — |  |
| `formats.native_by_modality` | docs_ru/canon/architecture/modules/architecture_module_clipboard.md | — |  |
| `formats.native_types` | docs_ru/canon/architecture/modules/architecture_module_clipboard.md | — |  |
| `formats.table` | docs_ru/canon/architecture/modules/architecture_module_clipboard.md | — |  |
| `forward_group.heading_format` | docs_ru/canon/architecture/modules/architecture_module_forwarding.md | — |  |
| `frame_warnings.exposure_warning_stops` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `frames.max_per_call` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `fuzzy.margin` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `fuzzy.suggest_count` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `fuzzy.threshold` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `generation.cancel_powerless_policy` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `generation.chunk_tokens` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `generation.connect_timeout_sec` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `generation.cooling_sec` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `generation.half_answer_on_retry` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `generation.pause_queue_cap_mb` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `generation.read_timeout_sec` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `generation.retry_backoff_sec` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `generation.retry_max` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `generation.retry_policy` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `generation.watchdog_pause_grace_sec` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `generation.watchdog_timeout_sec` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `gost.default_style` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `grant.folder_tool` | docs_ru/canon/architecture/modules/architecture_module_skills.md | — |  |
| `grant.forbidden` | docs_ru/canon/architecture/modules/architecture_module_skills.md | — |  |
| `grant.reapply_dynamic` | docs_ru/canon/architecture/modules/architecture_module_skills.md | — |  |
| `grant.restricted_shelves` | docs_ru/canon/architecture/modules/architecture_module_skills.md | — |  |
| `grant.skill_folder_auto` | docs_ru/canon/architecture/modules/architecture_module_skills.md | — |  |
| `grants_changed.markers` | docs_ru/canon/architecture/modules/architecture_module_roles.md | — |  |
| `grouping.overflow` | docs_ru/canon/architecture/modules/architecture_module_roles.md | — |  |
| `grouping.token_budget` | docs_ru/canon/architecture/modules/architecture_module_roles.md | — |  |
| `gui.min_messages` | docs_ru/canon/architecture/modules/architecture_module_compress.md | — |  |
| `guid_check.enabled` | docs_ru/canon/architecture/modules/architecture_module_recognizer.md | — |  |
| `guid_check.templates` | docs_ru/canon/architecture/modules/architecture_module_recognizer.md | — |  |
| `hash.algorithm` | docs_ru/canon/architecture/modules/architecture_module_python_scripts.md, docs_ru/canon/architecture/modules/architecture_module_shell_commands.md | — |  |
| `hash.max_file_bytes` | docs_ru/canon/architecture/modules/architecture_module_python_scripts.md, docs_ru/canon/architecture/modules/architecture_module_shell_commands.md | — |  |
| `history.limit` | docs_ru/canon/architecture/modules/architecture_module_clipboard.md | — |  |
| `history.mode` | docs_ru/canon/architecture/modules/architecture_module_clipboard.md | — |  |
| `http.listen` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `http.max_redirects` | docs_ru/canon/architecture/modules/architecture_module_download.md | — |  |
| `http.read_timeout_sec` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `http.reconnect_sec` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `http.user_agent` | docs_ru/canon/architecture/modules/architecture_module_search.md | — |  |
| `imports.<клиент>` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — | семейство |
| `inference_check.stop_after_scans` | docs_ru/canon/architecture/modules/architecture_module_idle_guard.md | — |  |
| `info.faces` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `inhibitor.enabled` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `inhibitor.free_notifications_per_min` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `inhibitor.step_sec` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `inline.compress` | docs_ru/canon/architecture/modules/architecture_module_download.md | — |  |
| `inline.flush_bytes` | docs_ru/canon/architecture/modules/architecture_module_download.md | — |  |
| `inline.flush_seconds` | docs_ru/canon/architecture/modules/architecture_module_download.md | — |  |
| `inline.max_bytes` | docs_ru/canon/architecture/modules/architecture_module_download.md | — |  |
| `inline.max_bytes_no_compress` | docs_ru/canon/architecture/modules/architecture_module_download.md | — |  |
| `inline.text_types` | docs_ru/canon/architecture/modules/architecture_module_download.md | — |  |
| `inputs.<id>.value` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — | семейство |
| `interroom.reply_timeout_sec` | docs_ru/canon/architecture/modules/architecture_module_basic_tools.md | — |  |
| `isolation.image` | docs_ru/canon/architecture/modules/architecture_module_python_scripts.md | — |  |
| `isolation.mode` | docs_ru/canon/architecture/modules/architecture_module_python_scripts.md | — |  |
| `isolation.network` | docs_ru/canon/architecture/modules/architecture_module_python_scripts.md | — |  |
| `journal.keep` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `jpeg.default_quality` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `keyframes.count` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `kill.grace_seconds` | docs_ru/canon/architecture/modules/architecture_module_process_manager.md | — |  |
| `knowledge.*` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — | семейство |
| `knowledge.discovery_failure_ttl_sec` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `knowledge.models_ttl_sec` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `limits.answer_timeout_sec` | docs_ru/canon/architecture/modules/architecture_module_inference_effectors.md | — |  |
| `limits.chunk_upload_max` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `limits.command_body_max` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `limits.commands_per_line` | docs_ru/canon/architecture/modules/architecture_module_safe_shell.md | — |  |
| `limits.connect_timeout_s` | docs_ru/canon/architecture/modules/architecture_module_external_db.md | — |  |
| `limits.copy_window_bytes` | docs_ru/canon/architecture/modules/architecture_module_safe_shell.md | — |  |
| `limits.cortisol_cap_bytes` | docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md | — |  |
| `limits.default_max_bytes_total` | docs_ru/canon/architecture/modules/architecture_module_universal_access.md | — |  |
| `limits.default_max_tokens_total` | docs_ru/canon/architecture/modules/architecture_module_universal_access.md | — |  |
| `limits.default_times` | docs_ru/canon/architecture/modules/architecture_module_hints.md | — |  |
| `limits.download_timeout_s` | docs_ru/canon/architecture/modules/architecture_module_local_engines.md | — |  |
| `limits.expanded_bytes` | docs_ru/canon/architecture/modules/architecture_module_safe_shell.md | — |  |
| `limits.fetch_timeout_s` | docs_ru/canon/architecture/modules/architecture_module_mail.md | — |  |
| `limits.init_tools_cap` | docs_ru/canon/architecture/modules/architecture_module_mcp_server.md | — |  |
| `limits.input_bytes` | docs_ru/canon/architecture/modules/architecture_module_safe_shell.md | — |  |
| `limits.listen_max_seconds` | docs_ru/canon/architecture/modules/architecture_module_peripherals.md | — |  |
| `limits.max_attachments` | docs_ru/canon/architecture/modules/architecture_module_python_scripts.md, docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md | — |  |
| `limits.max_binary_in_bytes` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `limits.max_binary_out_bytes` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `limits.max_bindings_per_account` | docs_ru/canon/architecture/modules/architecture_module_messengers.md | — |  |
| `limits.max_body_mb` | docs_ru/canon/architecture/modules/architecture_module_net.md | — |  |
| `limits.max_console_chars` | docs_ru/canon/architecture/modules/architecture_module_python_scripts.md, docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md, docs_ru/canon/architecture/modules/architecture_module_typhon_light.md | — |  |
| `limits.max_description_chars` | docs_ru/canon/architecture/modules/architecture_module_graphs.md | — |  |
| `limits.max_duration_sec` | docs_ru/canon/architecture/modules/architecture_module_compress.md | — |  |
| `limits.max_graph_chars` | docs_ru/canon/architecture/modules/architecture_module_graphs.md | — |  |
| `limits.max_header_kb` | docs_ru/canon/architecture/modules/architecture_module_net.md | — |  |
| `limits.max_hint_tokens` | docs_ru/canon/architecture/modules/architecture_module_hints.md | — |  |
| `limits.max_links_per_graph` | docs_ru/canon/architecture/modules/architecture_module_graphs.md | — |  |
| `limits.max_llm_requests` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `limits.max_nodes_per_graph` | docs_ru/canon/architecture/modules/architecture_module_graphs.md | — |  |
| `limits.max_notification_len` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `limits.max_notifications` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `limits.max_output_chars` | docs_ru/canon/architecture/modules/architecture_module_shell_commands.md | — |  |
| `limits.max_parallel_sources` | docs_ru/canon/architecture/modules/architecture_module_universal_access.md | — |  |
| `limits.max_per_insert` | docs_ru/canon/architecture/modules/architecture_module_hints.md | — |  |
| `limits.max_request_bytes` | docs_ru/canon/architecture/modules/architecture_module_mcp_server.md | — |  |
| `limits.max_request_line_kb` | docs_ru/canon/architecture/modules/architecture_module_net.md | — |  |
| `limits.max_requests` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `limits.max_result_bytes` | docs_ru/canon/architecture/modules/architecture_module_external_db.md, docs_ru/canon/architecture/modules/architecture_module_local_db.md | — |  |
| `limits.max_results` | docs_ru/canon/architecture/modules/architecture_module_local_models.md | — |  |
| `limits.max_rows` | docs_ru/canon/architecture/modules/architecture_module_external_db.md, docs_ru/canon/architecture/modules/architecture_module_local_db.md | — |  |
| `limits.max_script_output_chars` | docs_ru/canon/architecture/modules/architecture_module_graphs.md | — |  |
| `limits.max_search_results` | docs_ru/canon/architecture/modules/architecture_module_mail.md | — |  |
| `limits.max_stop_console_chars` | docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md | — |  |
| `limits.max_ws_message_mb` | docs_ru/canon/architecture/modules/architecture_module_net.md | — |  |
| `limits.memory_cap_mb` | docs_ru/canon/architecture/modules/architecture_module_python_scripts.md, docs_ru/canon/architecture/modules/architecture_module_shell_commands.md, docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md | — |  |
| `limits.memory_hard_headroom_mb` | docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md | — |  |
| `limits.min_every_ktokens` | docs_ru/canon/architecture/modules/architecture_module_hints.md | — |  |
| `limits.min_every_messages` | docs_ru/canon/architecture/modules/architecture_module_hints.md | — |  |
| `limits.min_every_minutes` | docs_ru/canon/architecture/modules/architecture_module_hints.md | — |  |
| `limits.multiplier` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md, docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md | — |  |
| `limits.nesting` | docs_ru/canon/architecture/modules/architecture_module_safe_shell.md | — |  |
| `limits.node_letters_per_minute` | docs_ru/canon/architecture/modules/architecture_module_graphs.md | — |  |
| `limits.overflow.ignore_after` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `limits.overflow.kill_after` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `limits.parallel_downloads` | docs_ru/canon/architecture/modules/architecture_module_local_models.md | — |  |
| `limits.path_max_chars` | docs_ru/canon/architecture/modules/architecture_module_download.md | — |  |
| `limits.pause_resume_grace_sec` | docs_ru/canon/architecture/modules/architecture_module_compress.md | — |  |
| `limits.payload_max_bytes` | docs_ru/canon/architecture/modules/architecture_module_peripherals.md | — |  |
| `limits.pipeline_links` | docs_ru/canon/architecture/modules/architecture_module_safe_shell.md | — |  |
| `limits.poll_interval_s` | docs_ru/canon/architecture/modules/architecture_module_messengers.md | — |  |
| `limits.preview_max_bytes` | docs_ru/canon/architecture/modules/architecture_module_search.md | — |  |
| `limits.query_max_chars` | docs_ru/canon/architecture/modules/architecture_module_local_models.md, docs_ru/canon/architecture/modules/architecture_module_search.md | — |  |
| `limits.query_timeout_s` | docs_ru/canon/architecture/modules/architecture_module_external_db.md, docs_ru/canon/architecture/modules/architecture_module_local_db.md | — |  |
| `limits.send_timeout_s` | docs_ru/canon/architecture/modules/architecture_module_messengers.md | — |  |
| `limits.serotonin` | docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md | — |  |
| `limits.serotonin_assertions` | docs_ru/canon/architecture/modules/architecture_module_typhon_light.md | — |  |
| `limits.serotonin_effectors` | docs_ru/canon/architecture/modules/architecture_module_typhon_light.md | — |  |
| `limits.serotonin_tools` | docs_ru/canon/architecture/modules/architecture_module_typhon_light.md | — |  |
| `limits.sfs_max_bytes` | docs_ru/canon/architecture/modules/architecture_module_python_scripts.md | — |  |
| `limits.sfs_max_operation_bytes` | docs_ru/canon/architecture/modules/architecture_module_python_scripts.md | — |  |
| `limits.sfs_max_writes` | docs_ru/canon/architecture/modules/architecture_module_python_scripts.md | — |  |
| `limits.source_max_chars` | docs_ru/canon/architecture/modules/architecture_module_universal_access.md | — |  |
| `limits.tool_timeout_sec` | docs_ru/canon/architecture/modules/architecture_module_python_scripts.md, docs_ru/canon/architecture/modules/architecture_module_safe_shell.md, docs_ru/canon/architecture/modules/architecture_module_shell_commands.md, docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md | — |  |
| `limits.url_max_chars` | docs_ru/canon/architecture/modules/architecture_module_download.md | — |  |
| `limits.variants_per_declaration` | docs_ru/canon/architecture/modules/architecture_module_hints.md | — |  |
| `limits.whole_file_bytes` | docs_ru/canon/architecture/modules/architecture_module_safe_shell.md | — |  |
| `limits.window_uploads_max` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `limits.word_bytes` | docs_ru/canon/architecture/modules/architecture_module_safe_shell.md | — |  |
| `limits_audio.max_bytes` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `limits_audio.max_channels` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `limits_audio.max_duration_sec` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `limits_audio.sample_rates` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `limits_image.max_bytes` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `limits_image.max_pixels` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `limits_image.max_side` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `limits_video.formats` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `limits_video.max_bytes` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `limits_video.max_duration_sec` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `limits_video.max_side` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `list.include_command_line` | docs_ru/canon/architecture/modules/architecture_module_process_manager.md | — |  |
| `list.max_members_in_answer` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `list.max_rows` | docs_ru/canon/architecture/modules/architecture_module_process_manager.md | — |  |
| `lod.budget_fraction` | docs_ru/canon/architecture/modules/architecture_module_roles.md | — |  |
| `log.calibration` | docs_ru/canon/architecture/modules/architecture_module_idle_guard.md, docs_ru/canon/architecture/modules/architecture_module_loop_guard.md | — |  |
| `logging.forward` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `logging.level` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `measure.envelope_rows` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `measure.partials_lines` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `measure.what` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `menu.state_timeout_s` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `mesh.amount` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `messages.chunks_per_message` | docs_ru/canon/architecture/modules/architecture_module_inference_effectors.md | — |  |
| `metrics.averager_count` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `metrics.economy_default_cloud` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `metrics.enabled` | docs_ru/canon/architecture/modules/architecture_module_budget_control.md | — |  |
| `metrics.hardware_integrals` | docs_ru/canon/architecture/modules/architecture_module_budget_control.md | — |  |
| `metrics.kinds.<вид>` | docs_ru/canon/architecture/modules/architecture_module_budget_control.md | — | семейство |
| `metrics.speed_flush_sec` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `metrics.speed_samples` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `metrics.speed_window_samples` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `mirror.initial_tail` | docs_ru/canon/architecture/modules/architecture_module_mail.md | — |  |
| `mirror.load_older_batch` | docs_ru/canon/architecture/modules/architecture_module_mail.md | — |  |
| `mode.observe` | docs_ru/canon/architecture/modules/architecture_module_loop_guard.md | — |  |
| `models.agent_tools_enabled` | docs_ru/canon/architecture/modules/architecture_module_local_models.md | — |  |
| `models.catalog_sources` | docs_ru/canon/architecture/modules/architecture_module_local_models.md | — |  |
| `models.check_interval_hours` | docs_ru/canon/architecture/modules/architecture_module_local_models.md | — |  |
| `models.delete_mode` | docs_ru/canon/architecture/modules/architecture_module_local_models.md | — |  |
| `models.quota_gb` | docs_ru/canon/architecture/modules/architecture_module_local_models.md | — |  |
| `models.storage_root` | docs_ru/canon/architecture/modules/architecture_module_local_models.md | — |  |
| `monitor.tick_seconds` | docs_ru/canon/architecture/modules/architecture_module_autocompress.md | — |  |
| `mounts.inline_threshold_bytes` | docs_ru/canon/architecture/modules/architecture_module_python_scripts.md, docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md | — |  |
| `mounts.read_window_bytes` | docs_ru/canon/architecture/modules/architecture_module_python_scripts.md, docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md | — |  |
| `multimodal.animation_grid` | docs_ru/canon/architecture/modules/architecture_module_universal_access.md | — |  |
| `multimodal.enabled` | docs_ru/canon/architecture/modules/architecture_module_universal_access.md | — |  |
| `multimodal.max_image_mpix` | docs_ru/canon/architecture/modules/architecture_module_universal_access.md | — |  |
| `multimodal.max_images` | docs_ru/canon/architecture/modules/architecture_module_universal_access.md | — |  |
| `multimodal.policy` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `multimodal.policy.extensible` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `multimodal.policy.max_passes` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `native.enabled` | docs_ru/canon/architecture/modules/architecture_module_images.md, docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `nodes.agent_w` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `nodes.name_max_chars` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `nodes.tool_w` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `oauth.client_name` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `oauth.enabled` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `oauth.listener_idle_sec` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `oauth.login_timeout_sec` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `oauth.open_browser` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `oauth.redirect_host` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `operator.allow_globals_edit` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `operator.allow_meta_edit` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `outcome.marked` | docs_ru/canon/architecture/modules/architecture_module_recognizer.md | — |  |
| `outcome.unmarked` | docs_ru/canon/architecture/modules/architecture_module_recognizer.md | — |  |
| `pack.compress_instant` | docs_ru/canon/architecture/modules/architecture_module_recorder.md | — |  |
| `paths.auto_working_dir` | docs_ru/canon/architecture/modules/architecture_module_safe_shell.md | — |  |
| `pdf.split_max_parts` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `playback.position_cache_bytes` | docs_ru/canon/architecture/modules/architecture_module_recorder.md | — |  |
| `playback.position_cache_entries` | docs_ru/canon/architecture/modules/architecture_module_recorder.md | — |  |
| `plot.default_format` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `plot.default_theme` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `policies.default` | docs_ru/canon/architecture/modules/architecture_module_compress.md, docs_ru/canon/architecture/modules/architecture_module_loop_guard.md | — |  |
| `policies.dir` | docs_ru/canon/architecture/modules/architecture_module_compress.md, docs_ru/canon/architecture/modules/architecture_module_idle_guard.md | — |  |
| `policy.economy.level_mapping` | docs_ru/canon/architecture/modules/architecture_module_budget_control.md | — |  |
| `policy.finish.hard_threshold` | docs_ru/canon/architecture/modules/architecture_module_budget_control.md | — |  |
| `policy.finish.polite_threshold` | docs_ru/canon/architecture/modules/architecture_module_budget_control.md | — |  |
| `policy.provider.mapping` | docs_ru/canon/architecture/modules/architecture_module_budget_control.md | — |  |
| `policy.reminders.banks_path` | docs_ru/canon/architecture/modules/architecture_module_budget_control.md | — |  |
| `policy.reminders.probability_curve` | docs_ru/canon/architecture/modules/architecture_module_budget_control.md | — |  |
| `policy.reminders.rgb_curves` | docs_ru/canon/architecture/modules/architecture_module_budget_control.md | — |  |
| `pool.idle_seconds` | docs_ru/canon/architecture/modules/architecture_module_safe_shell.md | — |  |
| `pool.idle_ttl_s` | docs_ru/canon/architecture/modules/architecture_module_external_db.md | — |  |
| `pool.max_concurrent` | docs_ru/canon/architecture/modules/architecture_module_shell_commands.md | — |  |
| `pool.max_workers` | docs_ru/canon/architecture/modules/architecture_module_python_scripts.md, docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md, docs_ru/canon/architecture/modules/architecture_module_typhon_light.md | — |  |
| `pool.size` | docs_ru/canon/architecture/modules/architecture_module_safe_shell.md | — |  |
| `progress.min_percent` | docs_ru/canon/architecture/modules/architecture_module_download.md | — |  |
| `progress.min_seconds` | docs_ru/canon/architecture/modules/architecture_module_archives.md, docs_ru/canon/architecture/modules/architecture_module_download.md | — |  |
| `prompt.inline_limit_tokens` | docs_ru/canon/architecture/modules/architecture_module_python_scripts.md, docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md | — |  |
| `protected.extra_meta_keys` | docs_ru/canon/architecture/modules/architecture_module_interroom.md | — |  |
| `protected.meta_keys` | docs_ru/canon/architecture/modules/architecture_module_basic_tools.md | — |  |
| `protection.probe_bytes` | docs_ru/canon/architecture/modules/architecture_module_download.md | — |  |
| `protection.statuses` | docs_ru/canon/architecture/modules/architecture_module_download.md | — |  |
| `protection.vendors.<имя>` | docs_ru/canon/architecture/modules/architecture_module_download.md | — | семейство |
| `protocol.max_frame_mb` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `protocol.max_pending` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `protocol.name` | docs_ru/canon/architecture/modules/architecture_module_mcp_server.md | — |  |
| `protocol.request_timeout_sec` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `protocol.versions` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `providers.<имя>.*` | docs_ru/canon/architecture/modules/architecture_module_inference.md, docs_ru/canon/architecture/modules/architecture_module_search.md | — | семейство |
| `providers.<имя>.max_parallel` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — | семейство |
| `providers.<имя>.sampling.*` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — | семейство |
| `providers.duckduckgo.wire` | docs_ru/canon/architecture/modules/architecture_module_search.md | — |  |
| `quarantine.max_events` | docs_ru/canon/architecture/modules/architecture_module_messengers.md | — |  |
| `read.default_format` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `read.hidden_mode` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `read.pdf_show_uncertain` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `read.pptx_show_uncertain` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `read.preferred` | docs_ru/canon/architecture/modules/architecture_module_clipboard.md | — |  |
| `real_fs.deny_case_twins` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `real_fs.deny_real` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `record.autostart` | docs_ru/canon/architecture/modules/architecture_module_recorder.md | — |  |
| `record.branching` | docs_ru/canon/architecture/modules/architecture_module_recorder.md | — |  |
| `record.capture_triggers` | docs_ru/canon/architecture/modules/architecture_module_recorder.md | — |  |
| `record.detail` | docs_ru/canon/architecture/modules/architecture_module_recorder.md | — |  |
| `record.dir` | docs_ru/canon/architecture/modules/architecture_module_recorder.md | — |  |
| `record.i_every_p` | docs_ru/canon/architecture/modules/architecture_module_recorder.md | — |  |
| `record.mode` | docs_ru/canon/architecture/modules/architecture_module_recorder.md | — |  |
| `record.ring_duration_min` | docs_ru/canon/architecture/modules/architecture_module_recorder.md | — |  |
| `record.selective` | docs_ru/canon/architecture/modules/architecture_module_recorder.md | — |  |
| `record.target_fps` | docs_ru/canon/architecture/modules/architecture_module_recorder.md | — |  |
| `record.text_log` | docs_ru/canon/architecture/modules/architecture_module_recorder.md | — |  |
| `record.write_empty_frames` | docs_ru/canon/architecture/modules/architecture_module_recorder.md | — |  |
| `remarks.banks_path` | docs_ru/canon/architecture/modules/architecture_module_recognizer.md | — |  |
| `remarks.language` | docs_ru/canon/architecture/modules/architecture_module_recognizer.md | — |  |
| `remarks.variants` | docs_ru/canon/architecture/modules/architecture_module_recognizer.md | — |  |
| `render.antialias` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `render.default_detail` | docs_ru/canon/architecture/modules/architecture_module_recorder.md | — |  |
| `render.default_dpi` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `render.engine` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `render.flat_you` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `render.from_line` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `render.max_pages_per_call` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `render.max_processes` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `render.preserved_attachments` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `render.progress_every` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `render.resolution_x` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `render.samples` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `render.show_progress` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `render.system_fonts` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `render.thumb_width` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `render.tool_result_prefix` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `render.tool_unavailable` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `render.work_budget_multiplier` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `report.compact_faces` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `report.compact_tail` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `request.timeout_min_sec` | docs_ru/canon/architecture/modules/architecture_module_interroom.md | — |  |
| `reset.default_through` | docs_ru/canon/architecture/modules/architecture_module_budget_control.md | — |  |
| `reset.tick_period` | docs_ru/canon/architecture/modules/architecture_module_budget_control.md | — |  |
| `resources.<имя>.copies` | docs_ru/canon/architecture/modules/architecture_module_resource_locks.md | — | семейство |
| `resources.<имя>.vector` | docs_ru/canon/architecture/modules/architecture_module_resource_locks.md | — | семейство |
| `result.carry_meta` | docs_ru/canon/architecture/modules/architecture_module_compress.md | — |  |
| `result.default_prompt` | docs_ru/canon/architecture/modules/architecture_module_compress.md | — |  |
| `rights.cache_size` | docs_ru/canon/architecture/modules/architecture_module_recognizer.md | — |  |
| `rights.strength` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `rights.tools` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `root.args` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — |  |
| `root.kind` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — |  |
| `root.name` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — |  |
| `root.role` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — |  |
| `root.target_model` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — |  |
| `root.task` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — |  |
| `roots.paths` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `rotate.fill` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `runtime.fingerprint` | docs_ru/canon/architecture/modules/architecture_module_python_scripts.md | — |  |
| `runtime.interpreter` | docs_ru/canon/architecture/modules/architecture_module_python_scripts.md | — |  |
| `runtime.unbuffered` | docs_ru/canon/architecture/modules/architecture_module_python_scripts.md | — |  |
| `safety.deny_dot_write` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `sampling.delta_decay` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `sampling.delta_snap` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `sampling.max_tokens_per_answer` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `sampling.timeout_sec` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `scan.ignore_without_finish_task` | docs_ru/canon/architecture/modules/architecture_module_idle_guard.md | — |  |
| `scan.include_working_dir` | docs_ru/canon/architecture/modules/architecture_module_roles.md | — |  |
| `scan.period_sec` | docs_ru/canon/architecture/modules/architecture_module_idle_guard.md | — |  |
| `scan.reconcile_rooms_per_scan` | docs_ru/canon/architecture/modules/architecture_module_idle_guard.md | — |  |
| `scene.unit` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `scripts.auto_system_fonts` | docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md | — |  |
| `scripts.auto_working_dir` | docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md | — |  |
| `scripts.files` | docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md | — |  |
| `search.default_provider` | docs_ru/canon/architecture/modules/architecture_module_search.md | — |  |
| `search.max_files` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `search.max_images` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `search.max_results` | docs_ru/canon/architecture/modules/architecture_module_roles.md | — |  |
| `search.max_results_cap` | docs_ru/canon/architecture/modules/architecture_module_search.md | — |  |
| `search.provider_timeout_s` | docs_ru/canon/architecture/modules/architecture_module_search.md | — |  |
| `secrets.stub_template` | docs_ru/canon/architecture/modules/architecture_module_recognizer.md | — |  |
| `send.draft_by_default` | docs_ru/canon/architecture/modules/architecture_module_mail.md | — |  |
| `server.bind` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `server.default_bind` | docs_ru/canon/architecture/modules/architecture_module_net.md | — |  |
| `server.handshake_timeout_sec` | docs_ru/canon/architecture/modules/architecture_module_net.md | — |  |
| `server.idle_timeout_sec` | docs_ru/canon/architecture/modules/architecture_module_net.md | — |  |
| `server.inbound_idle_timeout_sec` | docs_ru/canon/architecture/modules/architecture_module_net.md | — |  |
| `server.max_connections` | docs_ru/canon/architecture/modules/architecture_module_net.md | — |  |
| `server.max_connections_per_listener` | docs_ru/canon/architecture/modules/architecture_module_net.md | — |  |
| `server.open_browser` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `server.outbound_idle_timeout_sec` | docs_ru/canon/architecture/modules/architecture_module_net.md | — |  |
| `server.port` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `server.tls_cert` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `server.users` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `servers.<сервер>` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — | семейство |
| `servers.<сервер>.lift` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — | семейство |
| `servers.<сервер>.prefix` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — | семейство |
| `shells.allow_wsl` | docs_ru/canon/architecture/modules/architecture_module_shell_commands.md | — |  |
| `shells.extra` | docs_ru/canon/architecture/modules/architecture_module_shell_commands.md | — |  |
| `shells.windows_default` | docs_ru/canon/architecture/modules/architecture_module_shell_commands.md | — |  |
| `silence.min_seconds` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `silence.threshold_db` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `snapshot_tree.budget_bytes` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `snapshot_tree.context_idle_sec` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `snapshot_tree.journal_limit` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `snapshot_tree.max_entries` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `snapshots.enabled` | docs_ru/canon/architecture/modules/architecture_module_budget_control.md | — |  |
| `snapshots.max_files` | docs_ru/canon/architecture/modules/architecture_module_budget_control.md | — |  |
| `snapshots.on_reset` | docs_ru/canon/architecture/modules/architecture_module_budget_control.md | — |  |
| `snapshots.period` | docs_ru/canon/architecture/modules/architecture_module_budget_control.md | — |  |
| `softcap.hard` | docs_ru/canon/architecture/modules/architecture_module_hints.md | — |  |
| `softcap.hard_everything_inside` | docs_ru/canon/architecture/modules/architecture_module_hints.md | — |  |
| `softcap.phrases` | docs_ru/canon/architecture/modules/architecture_module_hints.md | — |  |
| `softcap.soft` | docs_ru/canon/architecture/modules/architecture_module_hints.md | — |  |
| `spectrogram.canvas_pixels` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `spectrogram.text_rows` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `stages.healed_hold_sec` | docs_ru/canon/architecture/modules/architecture_module_loop_guard.md | — |  |
| `stamps.enabled_for_open` | docs_ru/canon/architecture/modules/architecture_module_universal_access.md | — |  |
| `stdio.inherit_env` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `stdio.kill_grace_sec` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `stdio.overflow_policy` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — |  |
| `stdio.queue_size` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — |  |
| `stdio.stderr_tail_kb` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `storyboard.canvas_pixels` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `storyboard.caption` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `storyboard.max_bytes` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `storyboard.max_frames` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `stream.fps` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `stream.ring_size` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `stream.session_buffer_max` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `stream.write_timeout_s` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `taboo.auto_external` | docs_ru/canon/architecture/modules/architecture_module_roles.md | — |  |
| `taboo.deny_lethal_triad` | docs_ru/canon/architecture/modules/architecture_module_roles.md | — |  |
| `texts.bank_en` | docs_ru/canon/architecture/modules/architecture_module_process_manager.md, docs_ru/canon/architecture/modules/architecture_module_python_scripts.md, docs_ru/canon/architecture/modules/architecture_module_safe_shell.md, docs_ru/canon/architecture/modules/architecture_module_shell_commands.md, docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md, docs_ru/canon/architecture/modules/architecture_module_typhon_light.md | — |  |
| `texts.bank_ru` | docs_ru/canon/architecture/modules/architecture_module_documents.md, docs_ru/canon/architecture/modules/architecture_module_process_manager.md, docs_ru/canon/architecture/modules/architecture_module_python_scripts.md, docs_ru/canon/architecture/modules/architecture_module_safe_shell.md, docs_ru/canon/architecture/modules/architecture_module_shell_commands.md, docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md, docs_ru/canon/architecture/modules/architecture_module_typhon_light.md | — |  |
| `thresholds.cooldown_seconds` | docs_ru/canon/architecture/modules/architecture_module_autocompress.md | — |  |
| `thresholds.keep_last_min_count_tokens` | docs_ru/canon/architecture/modules/architecture_module_autocompress.md | — |  |
| `thresholds.keep_last_n` | docs_ru/canon/architecture/modules/architecture_module_autocompress.md | — |  |
| `thresholds.keep_last_percent_of_tokens` | docs_ru/canon/architecture/modules/architecture_module_autocompress.md | — |  |
| `thresholds.threshold_percent` | docs_ru/canon/architecture/modules/architecture_module_autocompress.md | — |  |
| `thresholds.threshold_tokens_abs` | docs_ru/canon/architecture/modules/architecture_module_autocompress.md | — |  |
| `timeout.fixed_first_sec` | docs_ru/canon/architecture/modules/architecture_module_idle_guard.md | — |  |
| `timeout.mode` | docs_ru/canon/architecture/modules/architecture_module_idle_guard.md | — |  |
| `timeouts.capture_s` | docs_ru/canon/architecture/modules/architecture_module_peripherals.md | — |  |
| `timeouts.connect_s` | docs_ru/canon/architecture/modules/architecture_module_download.md | — |  |
| `timeouts.packet_timeout_s` | docs_ru/canon/architecture/modules/architecture_module_download.md | — |  |
| `tokens.audio_fallback_kbps` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `tokens.audio_per_second` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `tokens.chars_per_token` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `tokens.pixels_per_token` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md, docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `tokens.stub_tokens` | docs_ru/canon/architecture/modules/architecture_module_images.md, docs_ru/canon/architecture/modules/architecture_module_universal_access.md, docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `tokens.video_fallback_kbps` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `tokens.video_per_second` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |
| `tools.ascii_cols` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `tools.ascii_synthetic_repeat` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `tools.ascii_synthetic_top16` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `tools.canvas_color` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `tools.default_maxsplit` | docs_ru/canon/architecture/modules/architecture_module_typhon_light.md | — |  |
| `tools.default_sub_count` | docs_ru/canon/architecture/modules/architecture_module_typhon_light.md | — |  |
| `tools.deny_read_during_recording` | docs_ru/canon/architecture/modules/architecture_module_recorder.md | — |  |
| `tools.edit_snippet_lines` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `tools.frame_duration_ms` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `tools.get_markdown_toc_level` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `tools.line_width` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `tools.list_depth` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `tools.list_filter` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `tools.list_max_line_length` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `tools.list_max_lines` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `tools.max_patterns` | docs_ru/canon/architecture/modules/architecture_module_typhon_light.md | — |  |
| `tools.optional_over` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `tools.patch_fuzz` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `tools.read_line_numbers` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `tools.read_max_len` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `tools.rename.<сервер>.<mcp_имя>` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — | семейство |
| `tools.required.<сервер>.<тул>` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — | семейство |
| `tools.required_default` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `tools.resize_filter` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `tools.resolve_resource_links` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `tools.restore.<сервер>.<тул>` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — | семейство |
| `tools.sealed_max_files_per_folder` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `tools.sealed_max_folders_per_folder` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `tools.search_content_ext` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `tools.search_content_max_results` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `tools.search_content_max_size` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `tools.search_max_depth` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `tools.search_max_results` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `tools.search_max_scan_content` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `tools.search_max_scan_names` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `tools.search_max_seconds` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `tools.text_size` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `tools.timeout_sec` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `tools.trust_annotations` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `tools.view_max_tokens` | docs_ru/canon/architecture/modules/architecture_module_recorder.md | — |  |
| `tools.watermark_opacity` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `transaction.on_lost_anchor` | docs_ru/canon/architecture/modules/architecture_module_compress.md | — |  |
| `triad.deny_lethal_triad` | docs_ru/canon/architecture/modules/architecture_module_recognizer.md | — |  |
| `turntable.frames` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `uploads.keep_s` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `uploads.wait_s` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `vdisks.cluster` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `vdisks.dump_decrypt` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `vdisks.dump_max_size` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `vdisks.dump_on_delete` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `vdisks.dump_per_agent_per_hour` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `vdisks.encryption` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `vdisks.max_disk_size` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `vdisks.max_disks_per_agent` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `vdisks.max_disks_per_host` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `vdisks.max_disks_per_process` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `vdisks.max_total_per_agent` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `vdisks.max_total_per_host` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `vdisks.max_total_per_process` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `vdisks.startup` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `vdisks.watch_generation_ms` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `viewer.bake_size` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `viewer.cache_bytes` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `viewer.call_timeout_s` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `viewer.width` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `viewport.hardware` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `viewport.max_size` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `viewport.reject_empty_frame` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `views.<имя>.*` | docs_ru/canon/architecture/modules/architecture_module_budget_control.md | — | семейство |
| `views.preview_legend_limit` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `views.size` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `wait.max_timeout_sec` | docs_ru/canon/architecture/modules/architecture_module_basic_tools.md | — |  |
| `wait.progress_interval_sec` | docs_ru/canon/architecture/modules/architecture_module_basic_tools.md | — |  |
| `wait.restore_grace_sec` | docs_ru/canon/architecture/modules/architecture_module_basic_tools.md | — |  |
| `waiting.wait_tools` | docs_ru/canon/architecture/modules/architecture_module_autocompress.md | — |  |
| `watch.debounce_ms` | docs_ru/canon/architecture/modules/architecture_module_clipboard.md | — |  |
| `watch.poll_ms` | docs_ru/canon/architecture/modules/architecture_module_clipboard.md | — |  |
| `wave.ack_timeout_sec` | docs_ru/canon/architecture/modules/architecture_module_interroom.md | — |  |
| `wave.max_payload_mb` | docs_ru/canon/architecture/modules/architecture_module_interroom.md | — |  |
| `window.feed_messages` | docs_ru/canon/architecture/modules/architecture_module_loop_guard.md | — |  |
| `window.stream_chars` | docs_ru/canon/architecture/modules/architecture_module_loop_guard.md | — |  |
| `working_dir.default_name` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `working_dir.override` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `working_dir.seed` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `zones.thinking` | docs_ru/canon/architecture/modules/architecture_module_recognizer.md | — |  |

## Оповещения

_коды из §14а арх-доков модулей_

| Имя | Док | Код | Примечание |
|---|---|---|---|
| `archives.broken_member` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `archives.encrypted_no_password` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `archives.unsafe_member_rejected` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `autocompress.compress_failed` | docs_ru/canon/architecture/modules/architecture_module_autocompress.md | — |  |
| `autocompress.no_compress_module` | docs_ru/canon/architecture/modules/architecture_module_autocompress.md | — |  |
| `basic_tools.cross_edit_locked` | docs_ru/canon/architecture/modules/architecture_module_basic_tools.md | — |  |
| `basic_tools.delivery_timeout` | docs_ru/canon/architecture/modules/architecture_module_basic_tools.md | — |  |
| `bootstrap.apply_snapshot_failed` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — |  |
| `bootstrap.channel_closed` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — |  |
| `bootstrap.embedded` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — |  |
| `bootstrap.launch_params_timeout` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — |  |
| `bootstrap.message_not_sent` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — |  |
| `bootstrap.output_queue_overflow` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — |  |
| `bootstrap.role_unavailable` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — |  |
| `bootstrap.root_already_started` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — |  |
| `bootstrap.root_cancel_timeout` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — |  |
| `bootstrap.root_create_failed` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — |  |
| `bootstrap.target_model_ignored` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — |  |
| `bootstrap.unknown_owner_object` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — |  |
| `bootstrap.writer_failed` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — |  |
| `budget.config_invalid` | docs_ru/canon/architecture/modules/architecture_module_budget_control.md | — |  |
| `budget.dead_article` | docs_ru/canon/architecture/modules/architecture_module_budget_control.md | — |  |
| `budget.provider_mapping_dead` | docs_ru/canon/architecture/modules/architecture_module_budget_control.md | — |  |
| `budget.reset_denied` | docs_ru/canon/architecture/modules/architecture_module_budget_control.md | — |  |
| `clipboard.native_unavailable` | docs_ru/canon/architecture/modules/architecture_module_clipboard.md | — |  |
| `clipboard.platform_tool_missing` | docs_ru/canon/architecture/modules/architecture_module_clipboard.md | — |  |
| `clipboard.watcher_orphan_healed` | docs_ru/canon/architecture/modules/architecture_module_clipboard.md | — |  |
| `compress.addition_invalid` | docs_ru/canon/architecture/modules/architecture_module_compress.md | — |  |
| `compress.addition_not_resilient` | docs_ru/canon/architecture/modules/architecture_module_compress.md | — |  |
| `compress.anchor_lost` | docs_ru/canon/architecture/modules/architecture_module_compress.md | — |  |
| `compress.duration_exceeded` | docs_ru/canon/architecture/modules/architecture_module_compress.md | — |  |
| `compress.effector_failed` | docs_ru/canon/architecture/modules/architecture_module_compress.md | — |  |
| `compress.missing_entity` | docs_ru/canon/architecture/modules/architecture_module_compress.md | — |  |
| `compress.no_speaker_labels` | docs_ru/canon/architecture/modules/architecture_module_compress.md | — |  |
| `compress.result_prompt_bad_template` | docs_ru/canon/architecture/modules/architecture_module_compress.md | — |  |
| `documents.codec_crashed` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `documents.encrypted_no_password` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `documents.extract_failed` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `documents.limit_exceeded` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `download.compress_vanished` | docs_ru/canon/architecture/modules/architecture_module_download.md | — |  |
| `download.integrity_retry` | docs_ru/canon/architecture/modules/architecture_module_download.md | — |  |
| `download.resumed` | docs_ru/canon/architecture/modules/architecture_module_download.md | — |  |
| `external_db.connection_failed` | docs_ru/canon/architecture/modules/architecture_module_external_db.md | — |  |
| `external_db.driver_missing` | docs_ru/canon/architecture/modules/architecture_module_external_db.md | — |  |
| `external_db.name_collision` | docs_ru/canon/architecture/modules/architecture_module_external_db.md | — |  |
| `external_db.provider_invalid` | docs_ru/canon/architecture/modules/architecture_module_external_db.md | — |  |
| `files.canonize_link_depth` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `files.folder_descriptor_invalid` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `files.vdisk_attach_failed` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `files.vdisk_dump_failed` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `files.vdisk_quota_denied` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `files.vdisk_remote_clash` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `files.vdisk_restore_failed` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `files.vdisk_restore_skipped` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `files.vdisk_startup_failed` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `files.workspace_seed_copy_failed` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `forwarding.meta_conflict` | docs_ru/canon/architecture/modules/architecture_module_forwarding.md | — |  |
| `graphs.compensation_failed` | docs_ru/canon/architecture/modules/architecture_module_graphs.md | — |  |
| `graphs.created` | docs_ru/canon/architecture/modules/architecture_module_graphs.md | — |  |
| `graphs.node_rate_limited` | docs_ru/canon/architecture/modules/architecture_module_graphs.md | — |  |
| `graphs.script_output_missing` | docs_ru/canon/architecture/modules/architecture_module_graphs.md | — |  |
| `gui.ask_answered` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `gui.browser_failed` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `gui.caption_template_invalid` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `gui.chunk_upload_rejected` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `gui.custom_tab_call_failed` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `gui.empty_task_invalid` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `gui.files_menu_click_failed` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `gui.files_tree_click_failed` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `gui.gui_file_invalid` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `gui.insecure_bind` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `gui.menu_click_failed` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `gui.session_connected` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `gui.session_dropped` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `gui.settings_rejected` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `gui.settings_saved` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `gui.started` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `gui.stopped` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `gui.viewer_backend_failed` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `gui.viewer_manifest_invalid` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `gui.viewer_registered` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `hints.declaration_invalid` | docs_ru/canon/architecture/modules/architecture_module_hints.md | — |  |
| `hints.render_failed` | docs_ru/canon/architecture/modules/architecture_module_hints.md | — |  |
| `hints.softcap_refused` | docs_ru/canon/architecture/modules/architecture_module_hints.md | — |  |
| `idle_guard.calibration` | docs_ru/canon/architecture/modules/architecture_module_idle_guard.md | — |  |
| `idle_guard.idle_warning` | docs_ru/canon/architecture/modules/architecture_module_idle_guard.md | — |  |
| `idle_guard.policy_invalid` | docs_ru/canon/architecture/modules/architecture_module_idle_guard.md | — |  |
| `idle_guard.probe_cap_exceeded` | docs_ru/canon/architecture/modules/architecture_module_idle_guard.md | — |  |
| `idle_guard.stopped` | docs_ru/canon/architecture/modules/architecture_module_idle_guard.md | — |  |
| `idle_guard.unregistered_agent` | docs_ru/canon/architecture/modules/architecture_module_idle_guard.md | — |  |
| `inference.attempt_failed` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `inference.call_id_reformatted` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `inference.engine_died` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `inference.engine_start_failed` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `inference.models_discovery_failed` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `inference.models_warm_failed` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `inference.native_call_unparsed` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `inference.pair_rendered_as_text` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `inference.pause_queue_overflow` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `inference.policy_pass_cap` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `inference.politics_addition_invalid` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `inference.provider_cooling` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `inference.provider_switch_refused` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `inference.provider_unavailable` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `inference.provider_unreachable` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `inference.public_event_handler_failed` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `inference.recognizer_unavailable` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `inference.request_rejected` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `inference.retry_exhausted` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `inference.sampling_param_dropped` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `inference.sampling_sanitized` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `inference.scenario_script_failed` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `inference.stream_body_error` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `inference.stream_interrupted` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `inference.template_error` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `inference.trailing_assistant_skipped` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `inference.vram_blind` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `inference.watchdog_interrupted` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `inference_effectors.orphan_dropped` | docs_ru/canon/architecture/modules/architecture_module_inference_effectors.md | — |  |
| `inference_effectors.reasks_exhausted` | docs_ru/canon/architecture/modules/architecture_module_inference_effectors.md | — |  |
| `interroom.cross_edit_locked` | docs_ru/canon/architecture/modules/architecture_module_interroom.md | — |  |
| `interroom.request_timeout` | docs_ru/canon/architecture/modules/architecture_module_interroom.md | — |  |
| `interroom.wave_malformed` | docs_ru/canon/architecture/modules/architecture_module_interroom.md | — |  |
| `local_db.corrupted` | docs_ru/canon/architecture/modules/architecture_module_local_db.md | — |  |
| `local_db.created` | docs_ru/canon/architecture/modules/architecture_module_local_db.md | — |  |
| `local_db.locked_retry` | docs_ru/canon/architecture/modules/architecture_module_local_db.md | — |  |
| `local_engines.checksum_mismatch` | docs_ru/canon/architecture/modules/architecture_module_local_engines.md | — |  |
| `local_engines.inference_missing` | docs_ru/canon/architecture/modules/architecture_module_local_engines.md | — |  |
| `local_engines.install_failed` | docs_ru/canon/architecture/modules/architecture_module_local_engines.md | — |  |
| `local_engines.update_available` | docs_ru/canon/architecture/modules/architecture_module_local_engines.md | — |  |
| `local_models.checksum_mismatch` | docs_ru/canon/architecture/modules/architecture_module_local_models.md | — |  |
| `local_models.download_failed` | docs_ru/canon/architecture/modules/architecture_module_local_models.md | — |  |
| `local_models.quota_exceeded` | docs_ru/canon/architecture/modules/architecture_module_local_models.md | — |  |
| `local_models.update_available` | docs_ru/canon/architecture/modules/architecture_module_local_models.md | — |  |
| `loop_guard.budget_exceeded` | docs_ru/canon/architecture/modules/architecture_module_loop_guard.md | — |  |
| `loop_guard.calibration` | docs_ru/canon/architecture/modules/architecture_module_loop_guard.md | — |  |
| `loop_guard.loop_noted` | docs_ru/canon/architecture/modules/architecture_module_loop_guard.md | — |  |
| `loop_guard.policy_invalid` | docs_ru/canon/architecture/modules/architecture_module_loop_guard.md | — |  |
| `loop_guard.situational_loop` | docs_ru/canon/architecture/modules/architecture_module_loop_guard.md | — |  |
| `loop_guard.stopped` | docs_ru/canon/architecture/modules/architecture_module_loop_guard.md | — |  |
| `loop_guard.treatment_fallback` | docs_ru/canon/architecture/modules/architecture_module_loop_guard.md | — |  |
| `mail.account_failed` | docs_ru/canon/architecture/modules/architecture_module_mail.md | — |  |
| `mail.provider_invalid` | docs_ru/canon/architecture/modules/architecture_module_mail.md | — |  |
| `mail.send_failed` | docs_ru/canon/architecture/modules/architecture_module_mail.md | — |  |
| `mail.uidvalidity_changed` | docs_ru/canon/architecture/modules/architecture_module_mail.md | — |  |
| `mcp_server.export_filtered` | docs_ru/canon/architecture/modules/architecture_module_mcp_server.md | — |  |
| `mcp_server.listen_failed` | docs_ru/canon/architecture/modules/architecture_module_mcp_server.md | — |  |
| `mcp_server.no_recognizer` | docs_ru/canon/architecture/modules/architecture_module_mcp_server.md | — |  |
| `mcp_server.protocol_error` | docs_ru/canon/architecture/modules/architecture_module_mcp_server.md | — |  |
| `mcp_tools.bad_answer` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `mcp_tools.bad_frame` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `mcp_tools.binary_dropped` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `mcp_tools.config_error` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `mcp_tools.config_unknown_fields` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `mcp_tools.input_required` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `mcp_tools.limits_exceeded` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `mcp_tools.list_failed` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `mcp_tools.oauth_failed` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `mcp_tools.oauth_login_required` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `mcp_tools.oauth_refresh_failed` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `mcp_tools.oauth_signed_in` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `mcp_tools.restore_anomaly_output_present` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `mcp_tools.sampling_orphan_dropped` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `mcp_tools.server_down` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `mcp_tools.server_log` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `mcp_tools.server_start_failed` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `mcp_tools.server_unavailable` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `mcp_tools.settings_rejected` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `mcp_tools.structured_invalid` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `mcp_tools.tool_skipped` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `mcp_tools.unknown_content_block` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `messengers.account_failed` | docs_ru/canon/architecture/modules/architecture_module_messengers.md | — |  |
| `messengers.capability_denied` | docs_ru/canon/architecture/modules/architecture_module_messengers.md | — |  |
| `messengers.provider_invalid` | docs_ru/canon/architecture/modules/architecture_module_messengers.md | — |  |
| `messengers.quarantine` | docs_ru/canon/architecture/modules/architecture_module_messengers.md | — |  |
| `net.chrome_fallback` | docs_ru/canon/architecture/modules/architecture_module_net.md | — |  |
| `net.connection_limit` | docs_ru/canon/architecture/modules/architecture_module_net.md | — |  |
| `net.listener_died` | docs_ru/canon/architecture/modules/architecture_module_net.md | — |  |
| `net.port_bind_failed` | docs_ru/canon/architecture/modules/architecture_module_net.md | — |  |
| `net.resources_released` | docs_ru/canon/architecture/modules/architecture_module_net.md | — |  |
| `net.settings_rejected` | docs_ru/canon/architecture/modules/architecture_module_net.md | — |  |
| `net.tls_config_error` | docs_ru/canon/architecture/modules/architecture_module_net.md | — |  |
| `peripherals.device_error` | docs_ru/canon/architecture/modules/architecture_module_peripherals.md | — |  |
| `peripherals.no_devices` | docs_ru/canon/architecture/modules/architecture_module_peripherals.md | — |  |
| `process_manager.kill_failed` | docs_ru/canon/architecture/modules/architecture_module_process_manager.md | — |  |
| `process_manager.kill_outside_tree` | docs_ru/canon/architecture/modules/architecture_module_process_manager.md | — |  |
| `process_manager.list_truncated` | docs_ru/canon/architecture/modules/architecture_module_process_manager.md | — |  |
| `python_scripts.docker_unavailable` | docs_ru/canon/architecture/modules/architecture_module_python_scripts.md | — |  |
| `python_scripts.env_changed` | docs_ru/canon/architecture/modules/architecture_module_python_scripts.md | — |  |
| `python_scripts.facade_load_failed` | docs_ru/canon/architecture/modules/architecture_module_python_scripts.md | — |  |
| `python_scripts.hash_mismatch` | docs_ru/canon/architecture/modules/architecture_module_python_scripts.md | — |  |
| `python_scripts.interpreter_missing` | docs_ru/canon/architecture/modules/architecture_module_python_scripts.md | — |  |
| `python_scripts.memory_cap_hit` | docs_ru/canon/architecture/modules/architecture_module_python_scripts.md | — |  |
| `python_scripts.sfs_limit_hit` | docs_ru/canon/architecture/modules/architecture_module_python_scripts.md | — |  |
| `python_scripts.worker_crashed` | docs_ru/canon/architecture/modules/architecture_module_python_scripts.md | — |  |
| `recognizer.call_refused` | docs_ru/canon/architecture/modules/architecture_module_recognizer.md | — |  |
| `recognizer.oversized_message` | docs_ru/canon/architecture/modules/architecture_module_recognizer.md | — |  |
| `recognizer.parse_bug` | docs_ru/canon/architecture/modules/architecture_module_recognizer.md | — |  |
| `recorder.breakpoint_hit` | docs_ru/canon/architecture/modules/architecture_module_recorder.md | — |  |
| `recorder.folder_mark_failed` | docs_ru/canon/architecture/modules/architecture_module_recorder.md | — |  |
| `recorder.recording_deleted` | docs_ru/canon/architecture/modules/architecture_module_recorder.md | — |  |
| `recorder.recording_started` | docs_ru/canon/architecture/modules/architecture_module_recorder.md | — |  |
| `recorder.ring_trimmed` | docs_ru/canon/architecture/modules/architecture_module_recorder.md | — |  |
| `recorder.seek_performed` | docs_ru/canon/architecture/modules/architecture_module_recorder.md | — |  |
| `recorder.selective_seek_denied` | docs_ru/canon/architecture/modules/architecture_module_recorder.md | — |  |
| `recorder.storage_unavailable` | docs_ru/canon/architecture/modules/architecture_module_recorder.md | — |  |
| `recorder.trace_metadata_invalid` | docs_ru/canon/architecture/modules/architecture_module_recorder.md | — |  |
| `recorder.trigger_fired` | docs_ru/canon/architecture/modules/architecture_module_recorder.md | — |  |
| `resource_locks.double_release` | docs_ru/canon/architecture/modules/architecture_module_resource_locks.md | — |  |
| `resource_locks.evict_deadline_exceeded` | docs_ru/canon/architecture/modules/architecture_module_resource_locks.md | — |  |
| `roles.description_resolver_missing` | docs_ru/canon/architecture/modules/architecture_module_roles.md | — |  |
| `roles.duplicate_role_name` | docs_ru/canon/architecture/modules/architecture_module_roles.md | — |  |
| `roles.duplicate_tool_right` | docs_ru/canon/architecture/modules/architecture_module_roles.md | — |  |
| `roles.grouping_overflow` | docs_ru/canon/architecture/modules/architecture_module_roles.md | — |  |
| `roles.lod_floor` | docs_ru/canon/architecture/modules/architecture_module_roles.md | — |  |
| `roles.role_file_invalid` | docs_ru/canon/architecture/modules/architecture_module_roles.md | — |  |
| `roles.role_not_found` | docs_ru/canon/architecture/modules/architecture_module_roles.md | — |  |
| `roles.unknown_tool_in_role` | docs_ru/canon/architecture/modules/architecture_module_roles.md | — |  |
| `safe_shell.command_conflict` | docs_ru/canon/architecture/modules/architecture_module_safe_shell.md | — |  |
| `safe_shell.command_failed` | docs_ru/canon/architecture/modules/architecture_module_safe_shell.md | — |  |
| `safe_shell.command_load_failed` | docs_ru/canon/architecture/modules/architecture_module_safe_shell.md | — |  |
| `safe_shell.teardown_failed` | docs_ru/canon/architecture/modules/architecture_module_safe_shell.md | — |  |
| `safe_shell.worker_died` | docs_ru/canon/architecture/modules/architecture_module_safe_shell.md | — |  |
| `search.name_collision` | docs_ru/canon/architecture/modules/architecture_module_search.md | — |  |
| `search.provider_error` | docs_ru/canon/architecture/modules/architecture_module_search.md | — |  |
| `search.provider_invalid` | docs_ru/canon/architecture/modules/architecture_module_search.md | — |  |
| `shell_commands.hash_mismatch` | docs_ru/canon/architecture/modules/architecture_module_shell_commands.md | — |  |
| `shell_commands.no_shell_found` | docs_ru/canon/architecture/modules/architecture_module_shell_commands.md | — |  |
| `shell_commands.nonzero_exit` | docs_ru/canon/architecture/modules/architecture_module_shell_commands.md | — |  |
| `shell_commands.output_truncated` | docs_ru/canon/architecture/modules/architecture_module_shell_commands.md | — |  |
| `shell_commands.process_crashed` | docs_ru/canon/architecture/modules/architecture_module_shell_commands.md | — |  |
| `skills.grant_api_unavailable` | docs_ru/canon/architecture/modules/architecture_module_skills.md | — |  |
| `skills.grant_refused` | docs_ru/canon/architecture/modules/architecture_module_skills.md | — |  |
| `skills.grant_updated` | docs_ru/canon/architecture/modules/architecture_module_skills.md | — |  |
| `skills.manifest_forbidden_grant` | docs_ru/canon/architecture/modules/architecture_module_skills.md | — |  |
| `skills.name_collision` | docs_ru/canon/architecture/modules/architecture_module_skills.md | — |  |
| `skills.narrowed_load_skill` | docs_ru/canon/architecture/modules/architecture_module_skills.md | — |  |
| `skills.scan_error` | docs_ru/canon/architecture/modules/architecture_module_skills.md | — |  |
| `typhon_heavy.facade_load_failed` | docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md | — |  |
| `typhon_heavy.rights_mismatch` | docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md | — |  |
| `typhon_heavy.script_error` | docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md | — |  |
| `typhon_heavy.script_stopped` | docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md | — |  |
| `typhon_heavy.worker_crashed` | docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md | — |  |
| `typhon_light.assertion_failed_by_error` | docs_ru/canon/architecture/modules/architecture_module_typhon_light.md | — |  |
| `typhon_light.script_stopped` | docs_ru/canon/architecture/modules/architecture_module_typhon_light.md | — |  |
| `typhon_light.worker_crashed` | docs_ru/canon/architecture/modules/architecture_module_typhon_light.md | — |  |
| `uaccess.limit_cut` | docs_ru/canon/architecture/modules/architecture_module_universal_access.md | — |  |
| `uaccess.no_extractor` | docs_ru/canon/architecture/modules/architecture_module_universal_access.md | — |  |
| `uaccess.source_failed` | docs_ru/canon/architecture/modules/architecture_module_universal_access.md | — |  |

## Модули

_канонические имена по именам арх-доков_

| Имя | Док | Код | Примечание |
|---|---|---|---|
| `archives` | docs_ru/canon/architecture/modules/architecture_module_archives.md | — |  |
| `autocompress` | docs_ru/canon/architecture/modules/architecture_module_autocompress.md | — |  |
| `basic_tools` | docs_ru/canon/architecture/modules/architecture_module_basic_tools.md | — |  |
| `bootstrap` | docs_ru/canon/architecture/modules/architecture_module_bootstrap.md | — |  |
| `budget_control` | docs_ru/canon/architecture/modules/architecture_module_budget_control.md | — |  |
| `clipboard` | docs_ru/canon/architecture/modules/architecture_module_clipboard.md | — |  |
| `compress` | docs_ru/canon/architecture/modules/architecture_module_compress.md | — |  |
| `documents` | docs_ru/canon/architecture/modules/architecture_module_documents.md | — |  |
| `download` | docs_ru/canon/architecture/modules/architecture_module_download.md | — |  |
| `external_db` | docs_ru/canon/architecture/modules/architecture_module_external_db.md | — |  |
| `files` | docs_ru/canon/architecture/modules/architecture_module_files.md | — |  |
| `forwarding` | docs_ru/canon/architecture/modules/architecture_module_forwarding.md | — |  |
| `graphics3d` | docs_ru/canon/architecture/modules/architecture_module_graphics3d.md | — |  |
| `graphs` | docs_ru/canon/architecture/modules/architecture_module_graphs.md | — |  |
| `gui` | docs_ru/canon/architecture/modules/architecture_module_gui.md | — |  |
| `hardware` | docs_ru/canon/architecture/modules/architecture_module_hardware.md | — |  |
| `hints` | docs_ru/canon/architecture/modules/architecture_module_hints.md | — |  |
| `idle_guard` | docs_ru/canon/architecture/modules/architecture_module_idle_guard.md | — |  |
| `images` | docs_ru/canon/architecture/modules/architecture_module_images.md | — |  |
| `inference` | docs_ru/canon/architecture/modules/architecture_module_inference.md | — |  |
| `inference_effectors` | docs_ru/canon/architecture/modules/architecture_module_inference_effectors.md | — |  |
| `interroom` | docs_ru/canon/architecture/modules/architecture_module_interroom.md | — |  |
| `local_db` | docs_ru/canon/architecture/modules/architecture_module_local_db.md | — |  |
| `local_engines` | docs_ru/canon/architecture/modules/architecture_module_local_engines.md | — |  |
| `local_models` | docs_ru/canon/architecture/modules/architecture_module_local_models.md | — |  |
| `loop_guard` | docs_ru/canon/architecture/modules/architecture_module_loop_guard.md | — |  |
| `mail` | docs_ru/canon/architecture/modules/architecture_module_mail.md | — |  |
| `mcp_server` | docs_ru/canon/architecture/modules/architecture_module_mcp_server.md | — |  |
| `mcp_tools` | docs_ru/canon/architecture/modules/architecture_module_mcp_tools.md | — |  |
| `messengers` | docs_ru/canon/architecture/modules/architecture_module_messengers.md | — |  |
| `net` | docs_ru/canon/architecture/modules/architecture_module_net.md | — |  |
| `peripherals` | docs_ru/canon/architecture/modules/architecture_module_peripherals.md | — |  |
| `process_manager` | docs_ru/canon/architecture/modules/architecture_module_process_manager.md | — |  |
| `python_scripts` | docs_ru/canon/architecture/modules/architecture_module_python_scripts.md | — |  |
| `recognizer` | docs_ru/canon/architecture/modules/architecture_module_recognizer.md | — |  |
| `recorder` | docs_ru/canon/architecture/modules/architecture_module_recorder.md | — |  |
| `resource_locks` | docs_ru/canon/architecture/modules/architecture_module_resource_locks.md | — |  |
| `roles` | docs_ru/canon/architecture/modules/architecture_module_roles.md | — |  |
| `safe_shell` | docs_ru/canon/architecture/modules/architecture_module_safe_shell.md | — |  |
| `search` | docs_ru/canon/architecture/modules/architecture_module_search.md | — |  |
| `shell_commands` | docs_ru/canon/architecture/modules/architecture_module_shell_commands.md | — |  |
| `skills` | docs_ru/canon/architecture/modules/architecture_module_skills.md | — |  |
| `typhon_heavy` | docs_ru/canon/architecture/modules/architecture_module_typhon_heavy.md | — |  |
| `typhon_light` | docs_ru/canon/architecture/modules/architecture_module_typhon_light.md | — |  |
| `universal_access` | docs_ru/canon/architecture/modules/architecture_module_universal_access.md | — |  |
| `video_audio` | docs_ru/canon/architecture/modules/architecture_module_video_audio.md | — |  |

## Конфликты

Конфликт — не ошибка сборки: реестр обязан собраться всегда. Это список мест, где имя требует вердикта архитектора.

- `download` — одно имя в разных видах: module, tool
- `roles.duplicate_tool_right` — одно имя в разных видах: meta_key, notification
- совпадений имён §16 арх-доков с событиями ядра: 28 — ожидаемо, пока §16 не разделён на «модуль слушает» и «модуль приносит» (правка регламента структуры арх-дока)
- `kernel_activities_exist_by_text_atomic` — есть в коде (kernel/activities/manager.py:643), нет в доках
- `kernel_begin_block_read_atomic` — есть в коде (kernel/blocks/manager.py:854), нет в доках
- `kernel_cas_remove_unchanged_message_atomic` — есть в коде (kernel/activities/manager.py:1970), нет в доках
- `kernel_close_all_fs_watchers_of_atomic` — есть в коде (kernel/file_watch/manager.py:139), нет в доках
- `kernel_close_fs_watcher_atomic` — есть в коде (kernel/file_watch/manager.py:133), нет в доках
- `kernel_delete_all_acts_of_atomic` — есть в коде (kernel/acts/manager.py:331), нет в доках
- `kernel_delete_all_tools_of_atomic` — есть в коде (kernel/tools/manager.py:647), нет в доках
- `kernel_delete_event_kinds_of_atomic` — есть в коде (kernel/events/manager.py:192), нет в доках
- `kernel_delete_protected_setting_async` — есть в коде (kernel/modules/context.py:316, kernel/modules/manager.py:1067, kernel/modules/protocol.py:49), нет в доках
- `kernel_delete_room_if_exists_long_atomic` — есть в коде (kernel/activities/manager.py:1613), нет в доках
- `kernel_deserialize_first_non_atomic` — есть в коде (kernel/serialization/reader.py:303), нет в доках
- `kernel_discard_tool_atomic` — есть в коде (kernel/tools/manager.py:637), нет в доках
- `kernel_drop_quarantine_atomic` — есть в коде (kernel/acts/manager.py:506), нет в доках
- `kernel_find_chunk_anywhere_long_atomic` — есть в коде (kernel/activities/manager.py:1394), нет в доках
- `kernel_get_effector_atomic` — есть в коде (kernel/modules/context.py:1526, kernel/modules/protocol.py:552, kernel/multimodal/manager.py:388), нет в доках
- `kernel_get_execution_lifetime_atomic` — есть в коде (kernel/modules/context.py:1382, kernel/modules/protocol.py:494, kernel/tools/manager.py:739), нет в доках
- `kernel_get_feed_state_atomic` — есть в коде (kernel/activities/manager.py:1712), нет в доках
- `kernel_get_protected_setting_async` — есть в коде (kernel/modules/context.py:308, kernel/modules/manager.py:1052, kernel/modules/protocol.py:45), нет в доках
- `kernel_get_rules_history_settings_atomic` — есть в коде (kernel/modules/context.py:1332, kernel/modules/protocol.py:475, kernel/rules/engine.py:251), нет в доках
- `kernel_get_version_atomic` — есть в коде (kernel/kernel.py:812, kernel/modules/context.py:466, kernel/modules/protocol.py:120), нет в доках
- `kernel_global_add_atomic` — есть в коде (kernel/globals/manager.py:514, kernel/modules/context.py:1136, kernel/modules/protocol.py:393), нет в доках
- `kernel_global_compare_exchange_atomic` — есть в коде (kernel/globals/manager.py:522, kernel/modules/context.py:1140, kernel/modules/protocol.py:395), нет в доках
- `kernel_global_decrement_atomic` — есть в коде (kernel/globals/manager.py:510, kernel/modules/context.py:1144, kernel/modules/protocol.py:397), нет в доках
- `kernel_global_delete_atomic` — есть в коде (kernel/globals/manager.py:494, kernel/modules/context.py:1148, kernel/modules/protocol.py:399), нет в доках
- `kernel_global_exchange_atomic` — есть в коде (kernel/globals/manager.py:518, kernel/modules/context.py:1152, kernel/modules/protocol.py:401), нет в доках
- `kernel_global_exists_atomic` — есть в коде (kernel/globals/manager.py:490, kernel/modules/context.py:1156, kernel/modules/protocol.py:403), нет в доках
- `kernel_global_get_atomic` — есть в коде (kernel/globals/manager.py:478, kernel/modules/context.py:1160, kernel/modules/protocol.py:405), нет в доках
- `kernel_global_get_keys_atomic` — есть в коде (kernel/globals/manager.py:498, kernel/modules/context.py:1164, kernel/modules/protocol.py:407), нет в доках
- `kernel_global_get_pairs_atomic` — есть в коде (kernel/globals/manager.py:502, kernel/modules/context.py:1168, kernel/modules/protocol.py:409), нет в доках
- `kernel_global_increment_atomic` — есть в коде (kernel/globals/manager.py:506, kernel/modules/context.py:1172, kernel/modules/protocol.py:411), нет в доках
- `kernel_global_set_atomic` — есть в коде (kernel/globals/manager.py:486, kernel/modules/context.py:1180, kernel/modules/protocol.py:415), нет в доках
- `kernel_global_try_get_atomic` — есть в коде (kernel/globals/manager.py:482, kernel/modules/context.py:1184, kernel/modules/protocol.py:417), нет в доках
- `kernel_handle_loop_exception_non_atomic` — есть в коде (kernel/errors/manager.py:171), нет в доках
- `kernel_handle_uncaught_exception_non_atomic` — есть в коде (kernel/errors/manager.py:164), нет в доках
- `kernel_list_protected_settings_async` — есть в коде (kernel/modules/context.py:320, kernel/modules/manager.py:1074, kernel/modules/protocol.py:51), нет в доках
- `kernel_open_world_channel_non_atomic` — есть в коде (kernel/channels/manager.py:249), нет в доках
- `kernel_pour_returning_chunks_atomic` — есть в коде (kernel/activities/manager.py:1262), нет в доках
- `kernel_resolve_binary_chunk_atomic` — есть в коде (kernel/activities/manager.py:1786, kernel/modules/context.py:897, kernel/modules/protocol.py:290), нет в доках
- `kernel_resolve_chunk_atomic` — есть в коде (kernel/activities/manager.py:1781, kernel/modules/context.py:893, kernel/modules/protocol.py:289), нет в доках
- `kernel_retire_tools_of_async` — есть в коде (kernel/tools/manager.py:624), нет в доках
- `kernel_run_under_world_lock_long_atomic` — есть в коде (kernel/world_lock/manager.py:313), нет в доках
- `kernel_send_globals_snapshot_atomic` — есть в коде (kernel/channels/manager.py:286), нет в доках
- `kernel_set_protected_setting_async` — есть в коде (kernel/modules/context.py:312, kernel/modules/manager.py:1059, kernel/modules/protocol.py:47), нет в доках
- `kernel_set_room_shell_state_atomic` — есть в коде (kernel/activities/manager.py:1697), нет в доках
- `kernel_start_broadcast_atomic` — есть в коде (kernel/channels/manager.py:412), нет в доках
- `kernel_stop_tool_executions_of_atomic` — есть в коде (kernel/tools/manager.py:594), нет в доках
- `kernel_suggest_attachments_atomic` — есть в коде (kernel/activities/manager.py:1813, kernel/modules/context.py:889, kernel/modules/protocol.py:288), нет в доках
- `kernel_unregister_all_public_functions_of_atomic` — есть в коде (kernel/modules/manager.py:1705), нет в доках
- `kernel_unregister_request_handlers_of_atomic` — есть в коде (kernel/channels/manager.py:630), нет в доках
- `kernel_unsubscribe_all_of_atomic` — есть в коде (kernel/events/manager.py:321), нет в доках
- `kernel_validate_tool_call_atomic` — есть в коде (kernel/modules/context.py:1398, kernel/modules/protocol.py:502, kernel/tools/manager.py:707), нет в доках
