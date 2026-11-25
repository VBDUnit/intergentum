# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тексты модуля для агента на двух языках (навык tools §9а: тул сам ничего не переводит — словарь и язык системы).
Язык — глобальная переменная `kernel_language`; нет текста на языке — английский. Механизм защиты библиотеки в
текстах не упоминается (арх §7а, §13): «слишком тяжело» — без слов о том, почему."""
from modules.archives import state

LANGUAGE_VARIABLE = 'kernel_language'
DEFAULT_LANGUAGE = 'en'

TEXTS = {
    'extract_progress': {'ru': 'Извлечено файлов: {done} из {total}.',
                         'en': 'Files extracted: {done} of {total}.'},
    'extract_resume': {'ru': 'Продолжаю извлечение. Сохранено файлов: {done} из {total}.',
                       'en': 'Resuming extraction. Files saved: {done} of {total}.'},
    'disk_progress': {'ru': 'Записано файлов: {done} из {total}. Пропущено: {skipped}.',
                      'en': 'Files written: {done} of {total}. Skipped: {skipped}.'},
    'test_progress': {'ru': 'Проверено файлов: {done} из {total}.',
                      'en': 'Files checked: {done} of {total}.'},
    'create_prepare': {'ru': 'Подготовлено файлов для упаковки: {done}.',
                       'en': 'Files prepared for packing: {done}.'},
    'create_pack': {'ru': 'Упаковываю файлы: {count}.', 'en': 'Packing {count} files.'},
    'create_write': {'ru': 'Архив собран. Записываю файл.', 'en': 'Archive built. Writing the file.'},
    'checkpoint_invalid': {'ru': 'Извлечение прервано: сохранённое состояние повреждено или несовместимо.',
                           'en': 'Extraction interrupted: the saved state is damaged or incompatible.'},
    'checkpoint_body_missing': {'ru': 'Извлечение прервано: снимок не сохранил нужные данные чанка.',
                                'en': 'Extraction interrupted: the snapshot is missing required chunk data.'},
    'secret_lost': {'ru': 'Исполнение прервано загрузкой снимка: использованный секретный аргумент намеренно не сохранён.',
                    'en': 'Execution interrupted by snapshot restoration: a secret argument used in this call was intentionally not saved.'},
    'not_archive': {'ru': '{name} — не архив: по содержимому это не zip, tar, 7z, rar, gzip, bzip2, xz, cpio или ar.',
                    'en': '{name} is not an archive: by its content it is not zip, tar, 7z, rar, gzip, bzip2, xz, '
                          'cpio or ar.'},
    'one_file': {'ru': 'нужен ровно один архив в аргументе {argument}, получено {count}.',
                 'en': 'exactly one archive is expected in {argument}, got {count}.'},
    'one_of': {'ru': 'аргумент {argument}: одно из {choices}, получено {value!r}.',
               'en': 'argument {argument}: one of {choices}, got {value!r}.'},
    'bad_argument': {'ru': 'неверный аргумент: {error}', 'en': 'invalid argument: {error}'},
    'password': {'ru': '{name} зашифрован: дайте пароль аргументом password.',
                 'en': '{name} is encrypted: give the password in the password argument.'},
    'bad_password': {'ru': 'пароль к {name} не подошёл.', 'en': 'the password for {name} is wrong.'},
    'broken': {'ru': '{name} повреждён или прочитан не до конца ({detail}).',
               'en': '{name} is damaged or truncated ({detail}).'},
    'heavy': {'ru': '{name} слишком тяжёл или необычен для обработки: возьмите часть членов (members) и повторите.',
              'en': '{name} is too heavy or unusual to process: take a part of the members (members) and try again.'},
    'unsupported': {'ru': 'в {name} есть то, чего модуль не умеет ({detail}).',
                    'en': '{name} uses something the module does not support ({detail}).'},
    'no_member': {'ru': 'в {name} нет члена {detail}.', 'en': '{name} has no member {detail}.'},
    'header': {'ru': '{name}: формат {format}; файлов {files}, папок {dirs}; распакованный размер {size}{solid}{hidden}',
               'en': '{name}: format {format}; {files} files, {dirs} folders; unpacked size {size}{solid}{hidden}'},
    'solid': {'ru': '; сплошное сжатие (solid)', 'en': '; solid compression'},
    'hidden_headers': {'ru': '; заголовки зашифрованы', 'en': '; headers are encrypted'},
    'encrypted_mark': {'ru': 'зашифрован', 'en': 'encrypted'},
    'folded': {'ru': '… ещё {count} не показано (всего {total}).', 'en': '… {count} more not shown ({total} in all).'},
    'unsafe_title': {'ru': 'Не будут записаны на диск (опасное имя или вид члена):',
                     'en': 'Will not be written to disk (dangerous name or member kind):'},
    'unsafe_line': {'ru': '  {name} — {reason}', 'en': '  {name} — {reason}'},
    'empty': {'ru': '{name}: архив пуст.', 'en': '{name}: the archive is empty.'},
    'tree_title': {'ru': '{name} ({format}):', 'en': '{name} ({format}):'},
    'no_match': {'ru': 'в {name} нет членов по маскам: {members}.', 'en': '{name} has no members matching: {members}.'},
    'too_many': {'ru': 'подходит {count} файлов, в ленту за раз — не больше {limit}: сузьте members или распакуйте в '
                       'папку (dest).',
                 'en': '{count} files match, at most {limit} go into the feed at once: narrow members or extract to a '
                       'folder (dest).'},
    'extracted_feed': {'ru': 'вынуто файлов: {count}. Они приложены к ответу и видны как файлы (имя внутри архива → '
                             'имя вложения):\n{lines}',
                       'en': '{count} files extracted. They are attached to this answer and visible as files (name in '
                             'the archive → attachment name):\n{lines}'},
    'extracted_disk': {'ru': 'распаковано в {dest}: файлов {count}, папок {dirs}.',
                       'en': 'extracted to {dest}: {count} files, {dirs} folders.'},
    'strip_prefix_needs_dest': {'ru': 'Для strip_prefix укажите папку назначения dest.',
                                'en': 'Set dest to an output folder when using strip_prefix.'},
    'strip_prefix_invalid': {'ru': 'strip_prefix — относительный каталог внутри архива, например frames/camera/.',
                             'en': 'strip_prefix must be a relative folder inside the archive, such as frames/camera/.'},
    'strip_prefix_mismatch': {'ru': 'Член {member!r} находится вне каталога {prefix!r}. Уточните members или strip_prefix.',
                              'en': 'Member {member!r} is outside {prefix!r}. Adjust members or strip_prefix.'},
    'strip_prefix_collision': {'ru': 'Члены {first!r} и {second!r} конфликтуют по пути {target!r}. Уточните members.',
                               'en': 'Members {first!r} and {second!r} conflict at {target!r}. Adjust members.'},
    'extract_batch_stopped': {
        'ru': 'Распаковка остановлена: результаты извлечения не соответствуют плану. '
              'Уже записано в {dest}: файлов {count}, папок {dirs}.',
        'en': 'Extraction stopped because the results did not match the plan. '
              'Already written to {dest}: {count} files, {dirs} folders.',
    },
    'skipped_existing': {'ru': 'Уже были и не перезаписаны (overwrite=false): {names}',
                         'en': 'Already present and not overwritten (overwrite=false): {names}'},
    'no_dest': {'ru': 'папка назначения {dest} недоступна: {error}', 'en': 'the destination {dest} is not usable: {error}'},
    'test_ok': {'ru': '{name}: проверено файлов {count}, все целы.', 'en': '{name}: {count} files checked, all intact.'},
    'test_report': {'ru': '{name}: целы {ok} из {count}.', 'en': '{name}: {ok} of {count} intact.'},
    'test_broken': {'ru': 'Битые: {names}', 'en': 'Damaged: {names}'},
    'test_password': {'ru': 'Нужен пароль: {names}', 'en': 'Need a password: {names}'},
    'test_bad_password': {'ru': 'Пароль не подошёл: {names}', 'en': 'The password did not fit: {names}'},
    'test_unsupported': {'ru': 'Не проверить (не поддержано): {names}', 'en': 'Cannot check (unsupported): {names}'},
    'nothing_to_pack': {'ru': 'нечего упаковать: дайте вложения (files) и/или пути (paths).',
                        'en': 'nothing to pack: give attachments (files) and/or paths (paths).'},
    'names_count': {'ru': 'аргумент names: имён {names}, а файлов {count} — по одному имени на файл.',
                    'en': 'argument names: {names} names for {count} files — one name per file.'},
    'no_path': {'ru': 'пути {path} нет.', 'en': 'the path {path} does not exist.'},
    'bad_name': {'ru': 'имя {name!r} не годится для члена архива ({reason}): задайте другое аргументом names.',
                 'en': 'the name {name!r} is not fit for an archive member ({reason}): give another one in names.'},
    'duplicate_name': {'ru': 'в архиве два файла с одним именем {name!r}: дайте разные имена аргументом names.',
                       'en': 'two files would get the same name {name!r} in the archive: give different names in '
                             'names.'},
    'skipped_links': {'ru': 'Не упакованы (символьная ссылка ведёт вне упаковываемой папки, по кругу или туда, что уже '
                            'упаковано): {names}',
                      'en': 'Not packed (a symbolic link leads outside the folder being packed, in a loop or to what is '
                            'already packed): {names}'},
    'one_member': {'ru': 'формат {format} хранит ровно один файл, а дано {count}: возьмите zip или tar.',
                   'en': 'the {format} format holds exactly one file, {count} given: use zip or tar.'},
    'created_feed': {'ru': 'архив {format} собран: файлов {count}, {size} байт. Он приложен к ответу.',
                     'en': '{format} archive built: {count} files, {size} bytes. It is attached to this answer.'},
    'created_disk': {'ru': 'архив {format} записан в {dest}: файлов {count}, {size} байт.',
                     'en': '{format} archive written to {dest}: {count} files, {size} bytes.'},
    'exists': {'ru': '{dest} уже есть; перезаписать — overwrite=true.', 'en': '{dest} already exists; to replace it, '
                                                                          'overwrite=true.'},
    'aborted': {'ru': 'Работа прервана загрузкой состояния: повтор записал бы файлы второй раз. Проверьте результат и '
                      'повторите вызов, если нужно.',
                'en': 'The work was interrupted by a state load: a repeat would write the files a second time. Check '
                      'the result and repeat the call if needed.'},
}

#: Причины отказа записи на диск (коды `scan_name` и `check_kind` либы) — словами.
UNSAFE_REASONS = {
    'traversal': ('выход из папки через «..»', 'leaves the folder through ".."'),
    'absolute': ('абсолютный путь', 'absolute path'),
    'unc': ('сетевой путь', 'network path'),
    'drive': ('путь с буквой диска', 'path with a drive letter'),
    'ntfs_ads': ('скрытый поток NTFS («:» в имени)', 'hidden NTFS stream (":" in the name)'),
    'forbidden_char': ('запрещённый в именах файлов символ', 'a character not allowed in file names'),
    'control_char': ('управляющий символ в имени', 'a control character in the name'),
    'rtl_override': ('символ направления текста маскирует расширение', 'a text-direction character disguises the '
                                                                        'extension'),
    'dots_spaces': ('точки или пробелы в конце имени', 'dots or spaces at the end of a name'),
    'reserved_name': ('зарезервированное имя устройства', 'a reserved device name'),
    'empty': ('пустое имя', 'empty name'),
    'empty_after_norm': ('пустое имя', 'empty name'),
    'escape_realpath': ('путь уходит из папки назначения', 'the path leaves the destination folder'),
    'symlink': ('символическая ссылка', 'symbolic link'),
    'hardlink': ('жёсткая ссылка', 'hard link'),
    'unsafe_type': ('спецфайл (устройство, канал, сокет)', 'special file (device, pipe, socket)'),
    'setuid': ('биты setuid/setgid', 'setuid/setgid bits'),
    'name_collision': ('имя совпадает с другим членом', 'the name collides with another member'),}


def language():
    found, value = state.CTX.kernel_global_try_get_atomic(LANGUAGE_VARIABLE)
    return value if found and value in ('ru', 'en') else DEFAULT_LANGUAGE


def text(key, **values):
    entry = TEXTS[key]
    return entry.get(language(), entry[DEFAULT_LANGUAGE]).format(**values)


def reason(code):
    ru, en = UNSAFE_REASONS.get(code, (code, code))
    return ru if language() == 'ru' else en
