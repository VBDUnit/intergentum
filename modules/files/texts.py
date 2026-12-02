# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тексты тулов модуля работы с файлами для агента на двух языках (навык `tools` §9а: тул сам ничего не переводит —
банк и язык системы). Подстановка данных — `str.format`; язык — глобальная переменная `kernel_language`; нет текста
на языке — английский.

Тексты — ответы агенту: что сделано, почему отказ и что делать дальше. Исключения Python наружу не просачиваются
текстом: ответ мира (`OSError`) пересказывается его `strerror` и путём."""
from modules.files import state

LANGUAGE_VARIABLE = 'kernel_language'
DEFAULT_LANGUAGE = 'en'

FIXED = {
    # --- пути ---
    'path_empty': {'ru': 'путь пуст', 'en': 'the path is empty'},
    'path_escapes': {'ru': 'путь «{path}» выходит за базовую папку «{base}»',
                     'en': 'the path «{path}» leaves the base folder «{base}»'},
    'path_invalid': {'ru': 'путь «{path}» нельзя разобрать однозначно: {reason}',
                     'en': 'the path «{path}» cannot be resolved unambiguously: {reason}'},
    'path_link_loop': {'ru': 'путь «{path}»: слишком много ссылок подряд (возможна петля ссылок)',
                       'en': 'the path «{path}»: too many links in a row (possibly a link loop)'},
    'settings_file': {'ru': '«{path}» — файл настроек: его читают и меняют только тулы read_settings и write_settings',
                      'en': '«{path}» is a settings file: only the read_settings and write_settings tools read and '
                            'change it'},
    'os_error': {'ru': '{path}: {reason}', 'en': '{path}: {reason}'},
    'not_found': {'ru': '«{path}» не найден', 'en': '«{path}» not found'},
    'not_found_similar': {'ru': '«{path}» не найден; похожие: {names}', 'en': '«{path}» not found; similar: {names}'},
    'case_twin': {'ru': '«{path}»: рядом с «{part}» лежит «{twin}» — имена различаются только регистром; такой путь '
                        'отклоняется (на регистронезависимом диске это был бы один файл)',
                  'en': '«{path}»: «{twin}» lies next to «{part}» — the names differ only in case; such a path is '
                        'refused (on a case-insensitive drive it would be one file)'},
    'feed_attachment_destination': {
        'ru': '«{path}» — папка вложений вызывающего, доступная для чтения. Переданный чанк уже является вложением. '
              'Для сохранения копии выбери обычную папку.',
        'en': '«{path}» is the caller’s read-only attachment directory. The input chunk is already an attachment. '
              'Choose a regular directory to save a copy.'},
    'feed_read_only_destination': {
        'ru': '«{path}» — папка вложений вызывающего, доступная только для чтения. Выбери другой путь для записи.',
        'en': '«{path}» is the caller’s read-only attachment directory. Choose another destination.'},
    'not_a_file': {'ru': '«{path}» — папка, а не файл', 'en': '«{path}» is a folder, not a file'},
    'not_a_dir': {'ru': '«{path}» — файл, а не папка', 'en': '«{path}» is a file, not a folder'},
    # --- аргументы ---
    'bad_int': {'ru': 'аргумент {name}: ожидается целое число{bounds}, получено «{value}»',
                'en': 'argument {name}: an integer{bounds} is expected, got «{value}»'},
    'bad_bool': {'ru': 'аргумент {name}: ожидается true или false, получено «{value}»',
                 'en': 'argument {name}: true or false is expected, got «{value}»'},
    'bad_choice': {'ru': 'аргумент {name}: допустимо {choices}, получено «{value}»',
                   'en': 'argument {name}: one of {choices} is expected, got «{value}»'},
    'bounds_ge': {'ru': ' не меньше {low}', 'en': ' not below {low}'},
    'bounds_range': {'ru': ' от {low} до {high}', 'en': ' from {low} to {high}'},
    'bad_encoding': {'ru': 'кодировки «{value}» нет', 'en': 'there is no encoding «{value}»'},
    # --- чтение ---
    'binary_file': {'ru': '«{path}» выглядит бинарным файлом — для него read_binary_file или бинарные тулы',
                    'en': '«{path}» looks like a binary file — use read_binary_file or the binary tools'},
    # Подсказки «дальше» — тем же тулом: имени другого тула у агента может не быть (ТЗ контракта вызова §8.2).
    'truncated': {'ru': '… показано {shown} из {total} знаков; дальше — read_file с max_len побольше (обрыв на '
                        'строке {next_line})',
                  'en': '… {shown} of {total} characters shown; for the rest — read_file with a larger max_len (cut '
                        'at line {next_line})'},
    'truncated_lines': {'ru': '… показано {shown} из {total} знаков диапазона; дальше — тот же тул с from_line '
                              '{next_line}',
                        'en': '… {shown} of {total} characters of the range shown; for the rest — the same tool with '
                              'from_line {next_line}'},
    'damaged': {'ru': 'в файле есть байты не в кодировке {codec} — они показаны знаком «�»',
                'en': 'the file has bytes outside the {codec} encoding — they are shown as «�»'},
    'stamp': {'ru': 'кодировка: {codec}; переводы строк: {newline}; BOM: {bom}; штамп: {stamp}',
              'en': 'encoding: {codec}; line breaks: {newline}; BOM: {bom}; stamp: {stamp}'},
    'yes': {'ru': 'да', 'en': 'yes'},
    'no': {'ru': 'нет', 'en': 'no'},
    'empty_file': {'ru': '(файл пуст)', 'en': '(the file is empty)'},
    'too_large': {'ru': '«{path}»: {size} байт — больше потолка {limit} байт для текста; читай по частям: '
                        'read_file_part или read_binary_file',
                  'en': '«{path}»: {size} bytes — above the {limit}-byte text ceiling; read it in parts: '
                        'read_file_part or read_binary_file'},
    'heading_at': {'ru': '«{heading}» (строка {line})', 'en': '«{heading}» (line {line})'},
    'lines_range': {'ru': 'строки {first}–{last} из {total}', 'en': 'lines {first}–{last} of {total}'},
    'lines_none': {'ru': 'в файле {total} строк — строк {first}+ нет', 'en': 'the file has {total} lines — no lines {first}+'},
    'lines_pair': {'ru': 'укажи одну пару: from_line[+to_line] или offset[+limit]',
                   'en': 'give one pair: from_line[+to_line] or offset[+limit]'},
    'part': {'ru': 'примерно {from_percent}–{to_percent}% файла (байты {start}–{end} из {size})',
             'en': 'about {from_percent}–{to_percent}% of the file (bytes {start}–{end} of {size})'},
    # --- листинги и сведения ---
    'listing_header': {'ru': '{path}: {count}', 'en': '{path}: {count}'},
    'listing_partial': {'ru': '… список неполный (max_lines={limit}); уточни path/filter',
                         'en': '… partial listing (max_lines={limit}); narrow path/filter'},
    'listing_clamped': {'ru': 'Пути сокращены; не копируй их, уточни path/filter.',
                         'en': 'Paths are abbreviated; do not copy them, narrow path/filter.'},
    'listing_filter_conflict': {'ru': 'filter: ??only_dirs?? и ??only_files?? нельзя указывать вместе',
                                 'en': 'filter: ??only_dirs?? and ??only_files?? cannot be combined'},
    'listing_width_depth': {'ru': 'max_line_length={width}: для YAML с max_depth={depth} нужно не меньше {minimum} '
                                 'символов, включая отступы и маркер сокращения',
                            'en': 'max_line_length={width}: YAML with max_depth={depth} needs at least {minimum} '
                                  'characters including indentation and the clamp marker'},
    'listing_empty': {'ru': '{path}: ничего', 'en': '{path}: nothing'},
    'listing_search_excluded': {'ru': '(исключена из обхода)', 'en': '(excluded from traversal)'},
    'listing_search_excluded_root': {'ru': '{path}: папка исключена из обхода. Для просмотра укажи max_depth=1.',
                                     'en': '{path}: folder excluded from traversal. To list it, use max_depth=1.'},
    'listing_totals': {'ru': '(всего в папке {files} файлов и {folders} подпапок)',
                       'en': '({files} files and {folders} subfolders in this folder in total)'},
    'file_info': {'ru': 'файл {path}\nразмер: {size} байт\nизменён: {modified}\nсоздан: {created}\nправа: {mode}\nштамп: {stamp}',
                  'en': 'file {path}\nsize: {size} bytes\nmodified: {modified}\ncreated: {created}\nmode: {mode}\nstamp: {stamp}'},
    'dir_info': {'ru': 'папка {path}\nэлементов: {count}\nизменена: {modified}\nсоздана: {created}\nправа: {mode}',
                 'en': 'folder {path}\nentries: {count}\nmodified: {modified}\ncreated: {created}\nmode: {mode}'},
    'tree_cut': {'ru': '… показано {limit} элементов, остальное обрезано (потолок — max_entries)',
                 'en': '… {limit} entries are shown, the rest is cut (the ceiling is max_entries)'},
    'tree_deep': {'ru': '… глубже уровня {depth} не показано; чтобы заглянуть глубже — max_depth',
                  'en': '… nothing below level {depth} is shown; to look deeper, pass max_depth'},
    'list_nothing_asked': {'ru': 'files и folders оба false — показывать нечего; оставь хотя бы одно true',
                           'en': 'files and folders are both false — there is nothing to show; leave at least one true'},
    # --- markdown ---
    'no_headings': {'ru': 'в «{path}» нет заголовков markdown', 'en': '«{path}» has no markdown headings'},
    'no_section': {'ru': 'раздела «{section}» в «{path}» нет', 'en': 'there is no section «{section}» in «{path}»'},
    'no_section_similar': {'ru': 'раздела «{section}» в «{path}» нет; похожие: {names}',
                           'en': 'there is no section «{section}» in «{path}»; similar: {names}'},
    'ambiguous_section': {'ru': 'раздел «{section}» неоднозначен: {names}', 'en': 'the section «{section}» is ambiguous: {names}'},
    'section_taken': {'ru': 'раздел: «{heading}» (строки {first}–{last})', 'en': 'section: «{heading}» (lines {first}–{last})'},
    'section_fuzzy': {'ru': 'раздела «{section}» нет; взят «{heading}» (сходство {percent}%), строки {first}–{last}',
                      'en': 'no section «{section}»; took «{heading}» ({percent}% similar), lines {first}–{last}'},
    # --- хеши, кодировки, сравнение ---
    'hash': {'ru': '{algorithm} {path}: {digest}', 'en': '{algorithm} {path}: {digest}'},
    'encoding_answer': {'ru': '{path}: {codec} (уверенность {confidence}%){bom}',
                        'en': '{path}: {codec} ({confidence}% confidence){bom}'},
    'encoding_bom': {'ru': ', с BOM', 'en': ', with BOM'},
    'encoding_binary': {'ru': '{path}: binary', 'en': '{path}: binary'},
    'patch_preview': {'ru': 'Предпросмотр. Файлы не изменены.', 'en': 'Preview only. Files were not changed.'},
    'diff_same': {'ru': 'различий нет', 'en': 'no differences'},
    'diff_one_of': {'ru': 'укажи ровно одно: other_path или text', 'en': 'give exactly one: other_path or text'},
    # --- несколько файлов ---
    'multiple_header': {'ru': '=== {path} ===', 'en': '=== {path} ==='},
    'multiple_paths_length': {'ru': 'Перечень путей должен быть текстом не длиннее {limit} знаков.',
                              'en': 'The path list must be text of at most {limit} characters.'},
    'multiple_paths_count': {'ru': 'За один вызов можно передать до {limit} путей.',
                             'en': 'Supply at most {limit} paths in one call.'},
    'multiple_cut': {'ru': '… достигнут общий лимит ответа. Продолжи с файла №{index} из списка.',
                     'en': '… total answer limit reached. Continue with file #{index} in the list.'},
    # --- запись ---
    'unencodable': {'ru': 'строка {line}: знака «{char}» нет в кодировке {codec} — файл не тронут; укажи encoding '
                          '(например utf-8) или замени знак',
                    'en': 'line {line}: the character «{char}» is not in the {codec} encoding — the file is untouched; '
                          'give encoding (e.g. utf-8) or replace the character'},
    'changed': {'ru': '«{path}» изменился после чтения (штамп {expect}, сейчас {stamp}, {size} байт) — файл не тронут; '
                      'возьми свежий штамп через get_file_info, перечитай нужные строки через read_file_lines и повтори',
                'en': 'Stamp mismatch for {path} (expected {expect}, current {stamp}, {size} bytes). Nothing was written. '
                      'Get the current stamp with get_file_info, read the affected lines with read_file_lines and retry.'},
    'exists': {'ru': '«{path}» уже существует', 'en': '«{path}» already exists'},
    'text_or_content': {'ru': 'нужно ровно одно: text (содержимое строкой) или content (содержимое одним чанком)',
                        'en': 'give exactly one: text (the content as a string) or content (the content as one chunk)'},
    'one_chunk': {'ru': 'content — ровно один чанк, передано {count}',
                  'en': 'content is exactly one chunk, {count} given'},
    'content_too_large': {'ru': '«{name}»: {size} байт — больше потолка {limit} байт для текста; файл не тронут',
                          'en': '«{name}»: {size} bytes — over the {limit}-byte limit for text; the file is untouched'},
    'content_not_utf8': {'ru': '«{name}» — не текст в UTF-8; файл не тронут (для исходных байтов используй mode=auto)',
                         'en': '«{name}» is not UTF-8 text; the file is untouched (use mode=auto for original bytes)'},
    'binary_encoding': {'ru': 'encoding применяется только к тексту; убери encoding для записи исходных байтов '
                             'или укажи mode=text для преобразования текста UTF-8',
                        'en': 'encoding applies only to text; omit encoding to write original bytes or use '
                              'mode=text to convert UTF-8 text'},
    'written': {'ru': '{path}: записано {lines} строк, {size} байт ({codec})',
                'en': '{path}: {lines} lines, {size} bytes written ({codec})'},
    'written_binary': {'ru': '{path}: записано {size} байт', 'en': '{path}: {size} bytes written'},
    'appended': {'ru': '{path}: дописана строка {line}', 'en': '{path}: line {line} appended'},
    'appended_big': {'ru': '{path}: дописано {size} байт, в файле {total} байт',
                     'en': '{path}: {size} bytes appended, the file has {total} bytes'},
    'section_replaced': {'ru': 'раздел «{heading}» заменён: строки {first}–{last}',
                         'en': 'section «{heading}» replaced: lines {first}–{last}'},
    'section_appended': {'ru': 'в раздел «{heading}» дописаны строки {first}–{last}',
                         'en': 'lines {first}–{last} appended to the section «{heading}»'},
    'busy': {'ru': '«{path}» уже занят — выбери другое имя или удали его',
             'en': '«{path}» is already taken — choose another name or delete it'},
    'same_path': {'ru': 'источник и цель — один путь «{path}»', 'en': 'the source and the target are one path «{path}»'},
    'into_itself': {'ru': 'папку «{source}» нельзя положить внутрь неё самой («{target}»)',
                    'en': 'the folder «{source}» cannot go inside itself («{target}»)'},
    'holds_settings': {'ru': 'в «{path}» лежит файл настроек «{settings}» — его не трогают файловые тулы',
                       'en': '«{path}» holds the settings file «{settings}» — the file tools do not touch it'},
    'copied': {'ru': 'скопировано: файлов {files}, папок {dirs}, {size} байт → {path}',
               'en': 'copied: {files} files, {dirs} folders, {size} bytes → {path}'},
    'deleted_file': {'ru': 'удалён файл {path}', 'en': 'deleted the file {path}'},
    'deleted_dir': {'ru': 'удалена папка {path}', 'en': 'deleted the folder {path}'},
    'dir_not_empty': {'ru': 'папка «{path}» не пуста — удалить с содержимым: recursive=true',
                      'en': 'the folder «{path}» is not empty — to delete it with its contents: recursive=true'},
    # --- правка по тексту ---
    'edit_old_empty': {'ru': 'old_text пуст: для вставки — insert_into_file, для нового файла — create_file',
                       'en': 'old_text is empty: to insert — insert_into_file, for a new file — create_file'},
    'edited_lines': {'ru': '{path}: строки {first}–{last} заменены, теперь {new_first}–{new_last}',
                     'en': '{path}: lines {first}–{last} replaced, now {new_first}–{new_last}'},
    'lines_shift': {'ru': 'номера строк ниже правки сдвинулись — перечитай перед следующей строчной правкой',
                    'en': 'line numbers below the edit shifted — read again before the next edit by lines'},
    'diff_one_file': {'ru': 'apply_diff правит один файл «{path}», а в блоках есть ещё: {other} — для нескольких '
                            'файлов есть apply_patch',
                      'en': 'apply_diff edits one file «{path}», but the blocks name more: {other} — apply_patch is for '
                            'several files'},
    'patch_empty': {'ru': 'нужен патч: аргумент patch', 'en': 'a patch is needed: the patch argument'},
    'expect_one': {'ru': 'expect — только у патча на один файл', 'en': 'expect is only for a patch to one file'},
    'insert_args': {'ru': 'нужны after_line и text', 'en': 'after_line and text are needed'},
    # --- поиск ---
    'query_empty': {'ru': 'запрос пуст', 'en': 'the query is empty'},
    'regex_unavailable': {'ru': 'режим regex сейчас недоступен — ищи в режиме text или glob',
                          'en': 'the regex mode is not available now — search in the text or glob mode'},
    'regex_error': {'ru': 'регулярное выражение «{pattern}»: {reason}', 'en': 'the regular expression «{pattern}»: {reason}'},
    'search_nothing': {'ru': 'ничего не найдено', 'en': 'nothing found'},
    'search_excluded_root': {'ru': '{path}: папка исключена из поиска через .folder.toml',
                             'en': '{path}: folder excluded from search through .folder.toml'},
    'search_excluded_folders': {'ru': '… папок пропущено по настройке .folder.toml: {count}',
                                'en': '… folders skipped due to .folder.toml: {count}'},
    'search_names_in_file': {'ru': '«{path}» — файл, а не папка: по именам ищут в папке; в этом файле — scope=content',
                             'en': '«{path}» is a file, not a folder: names are searched in a folder; inside this file '
                                   '— scope=content'},
    'search_binary_file': {'ru': '«{path}» — двоичный файл: по содержимому строками не ищется',
                           'en': '«{path}» is a binary file: its content is not searched by lines'},
    'search_file_cut': {'ru': '… в «{path}» просмотрены первые {size} байт; дальше — read_file с offset',
                        'en': '… only the first {size} bytes of «{path}» were searched; further — read_file with offset'},
    'search_similar': {'ru': 'ничего не найдено; похожие имена: {names}', 'en': 'nothing found; similar names: {names}'},
    'search_cut_results': {'ru': '… показаны первые {results} найденных; больше — max_results',
                           'en': '… the first {results} found are shown; for more — max_results'},
    'search_cut_scan': {'ru': '… поиск остановлен: просмотрено {scan}; дальше — path поуже',
                        'en': '… the search stopped: {scan} looked at; to go on — a narrower path'},
    'search_cut_time': {'ru': '… поиск остановлен по времени ({seconds} с); дальше — path поуже',
                        'en': '… the search stopped on time ({seconds} s); to go on — a narrower path'},
    # --- бинарные ---
    'one_binary_chunk': {'ru': 'content: нужно ровно одно бинарное вложение, получено {count}',
                         'en': 'content: exactly one binary attachment is needed, got {count}'},
    'beyond_end': {'ru': '«{path}»: байты {offset}+{length} за концом файла ({size} байт)',
                   'en': '«{path}»: bytes {offset}+{length} are past the end of the file ({size} bytes)'},
    'binary_resize_too_large': {'ru': '«{path}»: после правки было бы {size} байт — больше потолка {limit}; замени '
                                      'столько же байт, сколько во вложении',
                                'en': '«{path}»: the edit would make {size} bytes — above the {limit} ceiling; '
                                      'replace as many bytes as the attachment has'},
    'bad_hex': {'ru': 'signature: ожидаются hex-байты по два знака (например 89504e47), получено «{value}»',
                'en': 'signature: hex bytes of two characters are expected (e.g. 89504e47), got «{value}»'},
    'binary_none': {'ru': '{path}: вхождений нет', 'en': '{path}: no occurrences'},
    'binary_hits': {'ru': '{path}: вхождений {count}: {positions}', 'en': '{path}: {count} occurrences: {positions}'},
    'filled_yes': {'ru': '{path}: да — все {size} байт равны {value}', 'en': '{path}: yes — all {size} bytes equal {value}'},
    'filled_no': {'ru': '{path}: нет — не все {size} байт равны {value}',
                  'en': '{path}: no — not all {size} bytes equal {value}'},
    # --- обрыв по снимку ---
    'aborted': {'ru': 'Работа прервана загрузкой состояния: повтор мог бы сделать правку дважды или не туда. '
                      'Проверь файл и повтори, если нужно.',
                'en': 'The work was interrupted by a state load: a repeat could apply the edit twice or in the wrong '
                      'place. Check the file and repeat if needed.'},
    # --- виртуальные диски ---
    'vdisk_created': {'ru': 'диск «{name}» создан: {size}, кластер {cluster} Б, шифрование {encryption}{shading}',
                      'en': 'the disk «{name}» was created: {size}, cluster {cluster} B, encryption {encryption}{shading}'},
    'vdisk_shading': {'ru': '; затеняет настоящий «{name}»: пути с этим именем теперь ведут на виртуальный диск',
                      'en': '; it shades the real «{name}»: paths with this name now lead to the virtual disk'},
    'vdisk_deleted': {'ru': 'диск «{name}» удалён', 'en': 'the disk «{name}» was deleted'},
    'vdisk_modified': {'ru': 'диск «{name}»: {changes}', 'en': 'the disk «{name}»: {changes}'},
    'vdisk_none': {'ru': 'виртуальных дисков нет', 'en': 'there are no virtual disks'},
    'vdisk_line': {'ru': '{name} — {sort}, {size}, занято {used}{flags}', 'en': '{name} — {sort}, {size}, {used} used{flags}'},
    'vdisk_info': {'ru': 'диск «{name}»: {sort}; объём {size}; занято {used}; кластер {cluster} Б; шифрование {cipher}; '
                         'виден в списке: {visible}; потомкам: {children}; сохранение: {save_policy}{flags}',
                   'en': 'the disk «{name}»: {sort}; size {size}; used {used}; cluster {cluster} B; encryption {cipher}; '
                         'visible in the list: {visible}; to descendants: {children}; saving: {save_policy}{flags}'},
    'vdisk_private': {'ru': 'приватный', 'en': 'private'},
    'vdisk_global': {'ru': 'глобальный', 'en': 'global'},
    'vdisk_flag_hidden': {'ru': ', скрыт', 'en': ', hidden'},
    'vdisk_flag_shading': {'ru': ', затеняет настоящий', 'en': ', shades a real one'},
    'vdisk_flag_suspect': {'ru': ', под подозрением после сбоя записи ({state})',
                           'en': ', suspect after a broken write ({state})'},
    'vdisk_name': {'ru': 'имя диска «{name}» не годится: {reason}', 'en': 'the disk name «{name}» is not usable: {reason}'},
    'vdisk_exists': {'ru': '«{name}» уже занято: {reason}', 'en': '«{name}» is already taken: {reason}'},
    'vdisk_quota': {'ru': 'диск не создан — квота: {reason}', 'en': 'the disk was not created — quota: {reason}'},
    'vdisk_not_found': {'ru': 'диска «{name}» нет; видимые: {names}', 'en': 'there is no disk «{name}»; visible: {names}'},
    'vdisk_not_owner': {'ru': 'диск «{name}» не твой: менять и удалять его может только создатель',
                        'en': 'the disk «{name}» is not yours: only its creator may change or delete it'},
    'vdisk_wrong_sort': {'ru': '«{name}» — {sort} диск: для него тул {tool}', 'en': '«{name}» is a {sort} disk: use {tool}'},
    'vdisk_size': {'ru': 'объём «{value}» не разобран: число байт или с единицей (KB, MB, GB, TB)',
                   'en': 'the size «{value}» is not understood: bytes or a number with a unit (KB, MB, GB, TB)'},
    'vdisk_params': {'ru': 'параметры «{value}» не разобраны: пары ключ=значение через запятую; ключи: {keys}',
                     'en': 'the params «{value}» are not understood: key=value pairs separated by commas; keys: {keys}'},
    'vdisk_image': {'ru': 'образ диска — отказ: {reason}', 'en': 'disk image refused: {reason}'},
    'vdisk_image_open': {'ru': 'открытый', 'en': 'open'},
    'vdisk_image_keyed': {'ru': 'зашифрован твоим ключом', 'en': 'encrypted with your key'},
    'vdisk_dumped': {'ru': 'образ диска «{name}» сохранён: {path} ({format}, {size}, {secrecy})',
                     'en': 'the image of the disk «{name}» was saved: {path} ({format}, {size}, {secrecy})'},
    'vdisk_mounted': {'ru': 'диск «{name}» поднят из образа: {size}', 'en': 'the disk «{name}» was mounted from the image: {size}'},

}


def language():
    found, value = state.CTX.kernel_global_try_get_atomic(LANGUAGE_VARIABLE)
    return value if found else DEFAULT_LANGUAGE


def text(key, **values):
    """Текст с данными на языке системы."""
    entry = FIXED[key]
    template = entry.get(language()) or entry[DEFAULT_LANGUAGE]
    return template.format(**values)
