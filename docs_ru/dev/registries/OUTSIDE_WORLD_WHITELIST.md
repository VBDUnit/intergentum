# Белый список «мимо актов» (генерируется `tools/registries/outside_world_whitelist.py`; руками не править)

Контрольная сумма: `35c6967c8c6a7151deaa298ddd7ee2737b6d2b799e40858991935a9020f661e3`

| Файл | Функция | Зачем мимо актов | Основание |
|---|---|---|---|
| `kernel/bootlog.py` | `BootLogger._write_direct` | прямая запись boot-лога до старта актов | вердикт A-02 |
| `kernel/notifications.py` | `KernelNotifications.kernel_notify_atomic` | дубль агонии ERROR/CRITICAL в stderr — тропа, которой ядро сообщает о баге самих актов | вердикт A-01 |
| `kernel/serialization/structural/detached.py` | `FileBody._fingerprint` | отпечаток файла тела у стороны без ядра (воркер) до и после чтения | 041 п.1; записка структурной сериализации §3.7 |
| `kernel/serialization/structural/detached.py` | `FileBody._read` | чтение файла тела стороной без ядра (воркер пула) | 041 п.1; записка структурной сериализации §3.7 |
| `kernel/transport/channel.py` | `DescriptorChannel.close_async` | канал байт стороны без ядра: закрыть дескриптор | 075 §1 |
| `kernel/transport/channel.py` | `DescriptorChannel.close_write_async` | канал байт стороны без ядра: закрыть дескриптор записи | 075 §1 |
| `kernel/transport/channel.py` | `_read_step` | канал байт стороны без ядра: чтение дескриптора | 075 §1 |
| `kernel/transport/channel.py` | `_write_all` | канал байт стороны без ядра: запись в дескриптор | 075 §1 |
| `kernel/transport/pipe_wait.py` | `<module>` | ожидание данных в трубе: select / PeekNamedPipe по платформе | 075 §2; вердикт 3.3 |
| `kernel/transport/pipe_wait.py` | `wait_readable` | ожидание данных в трубе квантами — ядро и сторона без ядра | 075 §2; вердикт 3.3 |
| `kernel/workers/executor.py` | `WorkerExecutor.__init__` | исполнитель воркера — процесс без ядра: pid родителя | 045 |
| `kernel/workers/executor.py` | `WorkerExecutor._parent_alive` | исполнитель воркера: жив ли родитель | 045 |
| `kernel/workers/executor.py` | `mark_progress` | метка хода в stderr воркера | 045; ТЗ 1.11г |
| `sync/os_world.py` | `*` | поставщик мира слоя примитивов на ОС | 006 «Мир — поставщиком» |
| `sync/processes.py` | `*` | ответы ОС о процессах для поставщика мира | 006 «Мир — поставщиком» |
| `sync/shared_memory.py` | `LockFile.open` | файл замков сегмента — субстрат межпроцессного примитива | 006 «Межпроцессный этаж» |
| `sync/shared_memory.py` | `LockFile.unlink` | файл замков сегмента — субстрат межпроцессного примитива | 006 «Межпроцессный этаж» |
