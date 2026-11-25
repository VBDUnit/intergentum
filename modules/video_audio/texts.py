# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тексты модуля для агента на двух языках (навык tools §9а: тул сам ничего не переводит — словарь и язык системы).
Язык — глобальная переменная `kernel_language`; нет текста на языке — английский. Механизм защиты библиотек в
текстах не упоминается: «слишком тяжело» — без слов о том, почему (арх §14а: ни содержимого, ни имён сверх видимого
имени чанка)."""
from modules.video_audio import state

LANGUAGE_VARIABLE = 'kernel_language'
DEFAULT_LANGUAGE = 'en'

TEXTS = {
    'not_audio': {'ru': '{name} — не звук (по содержимому формат не распознан).',
                  'en': '{name} is not audio (no known format in its content).'},
    'not_video': {'ru': '{name} — не видео (по содержимому контейнер не распознан).',
                  'en': '{name} is not a video (no known container in its content).'},
    'one_chunk': {'ru': 'нужно ровно одно вложение в аргументе {argument}, получено {count}.',
                  'en': 'exactly one attachment is expected in {argument}, got {count}.'},
    'two_or_more': {'ru': 'нужно два вложения или больше в аргументе {argument}, получено {count}.',
                    'en': 'two or more attachments are expected in {argument}, got {count}.'},
    'bad_argument': {'ru': 'неверный аргумент: {error}', 'en': 'invalid argument: {error}'},
    'broken': {'ru': 'файл повреждён или не поддерживается ({error}).',
               'en': 'the file is broken or not supported ({error}).'},
    'too_heavy': {'ru': 'задача слишком тяжёлая или необычная для обработки: возьмите фрагмент короче и повторите.',
                  'en': 'the task is too heavy or unusual to process: take a shorter fragment and try again.'},
    'failed': {'ru': 'обработка не удалась; подробности доступны оператору.',
               'en': 'processing failed; diagnostics are available to the operator.'},
    'operator_diagnostics': {'ru': 'Подробности доступны оператору.',
                             'en': 'Diagnostics are available to the operator.'},
    'effector_input_rejected': {'ru': 'Эффектор отклонил входные данные.', 'en': 'The effector rejected the input.'},
    'unsupported_audio': {'ru': 'этот формат или режим чтения звука не поддерживается.',
                          'en': 'this audio format or reading mode is not supported.'},
    'malformed_audio': {'ru': 'звуковой файл или отсчёты повреждены.', 'en': 'the audio file or samples are damaged.'},
    'malformed_video': {'ru': 'видеоконтейнер повреждён или недоступен.', 'en': 'the video container is damaged or unavailable.'},
    'video_argument': {'ru': 'запрошенная дорожка, формат или режим чтения видео недоступны.',
                       'en': 'the requested track, format or video reading mode is unavailable.'},
    'frame_times_required': {'ru': 'Укажите хотя бы один момент отбора кадров.',
                             'en': 'Give at least one valid time to sample a frame.'},
    'frame_crop_format': {'ru': 'Кроп задаётся как WxH или WxH+X+Y в пикселях, с положительными W и H.',
                          'en': 'Give crop as WxH or WxH+X+Y in pixels with positive W and H.'},
    'frame_crop_outside': {'ru': 'Прямоугольник кропа выходит за границы выбранного кадра.',
                           'en': 'The crop rectangle is outside the selected frame.'},
    'frame_decode_unavailable': {'ru': 'Не удалось прочитать запрошенный видеокадр.',
                                  'en': 'The requested video frame could not be decoded.'},
    'frame_sample': {'ru': 'Кадр {index} · запрос {requested} · время кадра {actual}',
                     'en': 'Frame {index} · requested {requested} · frame time {actual}'},
    'audio_argument': {'ru': 'входы или параметры несовместимы с этим замером.',
                       'en': 'the inputs or parameters are incompatible with this measurement.'},
    'progress_decode': {'ru': 'Идёт декодирование.', 'en': 'Decoding.'},
    'progress_encode': {'ru': 'Идёт кодирование.', 'en': 'Encoding.'},
    'progress_spectrum': {'ru': 'Идёт расчёт спектра.', 'en': 'Calculating the spectrum.'},
    'progress_frames': {'ru': 'Читаются кадры.', 'en': 'Reading frames.'},
    'storyboard_preview': {'ru': 'Кадр {index} · {time}', 'en': 'Frame {index} · {time}'},
    'storyboard_assembling': {'ru': 'Кадры извлечены ({count}). Собираю коллаж.',
                             'en': 'Frames extracted ({count}). Assembling the storyboard.'},
    'progress_storyboard': {'ru': 'Идёт сборка коллажа.', 'en': 'Assembling the storyboard.'},
    'storyboard_extract_failed': {'ru': 'Извлечение кадров прервалось. {reason}',
                                 'en': 'Frame extraction failed. {reason}'},
    'storyboard_assemble_failed': {'ru': 'Кадры извлечены ({count}). Коллаж не собран. {reason}',
                                  'en': 'Frames extracted ({count}). Storyboard assembly failed. {reason}'},
    'storyboard_encode_failed': {'ru': 'Кадры извлечены ({count}). Не удалось закодировать результат в PNG. {reason}',
                                 'en': 'Frames extracted ({count}). Could not encode the result as PNG. {reason}'},
    'storyboard_write_failed': {'ru': 'Кадры извлечены ({count}). Результат не записан. {reason}',
                                'en': 'Frames extracted ({count}). Could not write the result. {reason}'},
    'storyboard_input_limit': {'ru': 'Сырые кадры занимают {size} байт при пределе чтения {limit} байт. '
                                    'Запросите меньше кадров.',
                               'en': 'Raw frames take {size} bytes and the read limit is {limit} bytes. '
                                     'Request fewer frames.'},
    'progress_process': {'ru': 'Идёт обработка.', 'en': 'Processing.'},
    'progress_items': {'ru': 'Подготовлено {done} из {total}.', 'en': 'Prepared {done} of {total}.'},
    'progress_measured': {'ru': 'Измерено звуков: {done} из {total}.', 'en': 'Measured {done} of {total} sounds.'},
    'not_decodable': {'ru': '{name}: кадры этого видео не читаются (нужен H.264 8 бит 4:2:0); звук и субтитры '
                            'доступны тулами video_extract_audio и video_subtitles.',
                      'en': '{name}: the frames of this video cannot be decoded (H.264 8-bit 4:2:0 is needed); the '
                            'audio and subtitles are available through video_extract_audio and video_subtitles.'},
    'no_audio_track': {'ru': '{name}: звуковой дорожки {track} нет. Дорожки в контейнере: {tracks}.',
                       'en': '{name}: there is no audio track {track}. Audio tracks in the container: {tracks}.'},
    'audio_track_unreadable': {'ru': '{name}: звуковая дорожка {track} найдена, но её не удалось прочитать. '
                                     'Дорожки в контейнере: {tracks}.',
                               'en': '{name}: audio track {track} was found but could not be read. '
                                     'Audio tracks in the container: {tracks}.'},
    'audio_track_empty': {'ru': '{name}: в заданном интервале нет звука для дорожки {track}.',
                          'en': '{name}: no audio for track {track} in the requested interval.'},
    'audio_extract_container': {'ru': '{name}: контейнер не поддерживает извлечение звуковых дорожек.',
                                'en': '{name}: audio track extraction is unavailable for this container.'},
    'video_pcm_time': {'ru': 'Дорожка №{track}. Время видео: {start} – {end} (по отсчётам, {rate} Гц).',
                       'en': 'Track #{track}. Video time: {start} – {end} (sample window, {rate} Hz).'},
    'video_fragment_time': {'ru': 'Дорожка №{track}. Время от начала извлечённого фрагмента. Запрошено: {start} – {end}.',
                            'en': 'Track #{track}. Time is relative to the extracted fragment. '
                                  'Requested interval: {start} – {end}.'},
    'video_packet_time': {'ru': 'Дорожка №{track}. Границы скопированных пакетов: {start} – {end}.',
                          'en': 'Track #{track}. Copied packet boundaries: {start} – {end}.'},
    'until_end': {'ru': 'до конца', 'en': 'to the end'},
    'edited_audio_time': {'ru': 'Время отсчитывается в смонтированной записи.',
                          'en': 'Time is measured on the edited audio timeline.'},
    'attached_video_time': {'ru': 'Временные отметки даны по шкале исходного видео.',
                             'en': 'Timestamps are on the source video timeline.'},
    'too_many_frames': {'ru': 'кадров вышло {count}, за вызов можно не больше {limit}: увеличьте шаг или сузьте '
                              'фрагмент.',
                        'en': '{count} frames requested, at most {limit} per call: increase the step or narrow the '
                              'fragment.'},
    'to_or_length': {'ru': 'нужно ровно одно из двух: to (конец куска) или length (длина куска).',
                     'en': 'give exactly one of the two: to (the end of the piece) or length (its length).'},
    'empty_result': {'ru': 'после операции звука не осталось.', 'en': 'no audio is left after the operation.'},
    'no_subtitles': {'ru': 'реплик в этом фрагменте нет.', 'en': 'there are no subtitle lines in this fragment.'},
    'no_dtmf': {'ru': 'сигналов DTMF не найдено.', 'en': 'no DTMF tones found.'},
    'audio_info': {'ru': 'формат: {format}; длительность: {duration}; частота: {rate} Гц; каналов: {channels}; '
                         'формат отсчёта: {sample_format}; битрейт: {bitrate} кбит/с; пик: {peak} дБ; среднее: {mean} '
                         'дБ; тишина: {silence}%',
                   'en': 'format: {format}; duration: {duration}; sample rate: {rate} Hz; channels: {channels}; '
                         'sample format: {sample_format}; bitrate: {bitrate} kbit/s; peak: {peak} dB; mean: {mean} '
                         'dB; silence: {silence}%'},
    'unknown_measurement': {'ru': 'невозможно определить', 'en': 'cannot be determined'},
    'video_info': {'ru': 'контейнер: {container}; длительность: {duration}; кадр: {size}; частота кадров: '
                         '{fps}; кадров: {frames}; кадры читаются: {decodable}; дорожки: {tracks}',
                   'en': 'container: {container}; duration: {duration}; frame: {size}; frame rate: {fps}; '
                         'frames: {frames}; frames decodable: {decodable}; tracks: {tracks}'},
    'no_files_door': {'ru': 'файлы недоступны: модуль файлов не загружен; дайте звук или видео вложением.',
                      'en': 'files are not available: the files module is not loaded; give the audio or video as an '
                            'attachment.'},
    'file_missing': {'ru': '{path}: файл не найден.', 'en': '{path}: no such file.'},
    'file_denied': {'ru': '{path}: доступ запрещён.', 'en': '{path}: access denied.'},
    'file_access_failed': {'ru': '{path}: файл недоступен.', 'en': '{path}: the file could not be accessed.'},
    'written': {'ru': 'записано: {path} ({size} байт)', 'en': 'written: {path} ({size} bytes)'},
    'copy_extension': {'ru': 'дорожка — {codec}, как есть она пишется в файл .{extension}: возьмите dest с этим '
                             'расширением или format=wav.',
                       'en': 'the track is {codec}; as is it is written to a .{extension} file: give dest with that '
                             'extension or use format=wav.'},
    'copy_raw': {'ru': 'кодек дорожки файлом как есть не отдаётся (Vorbis, AC-3, звук TS) — отдано WAV.',
                 'en': 'the track codec cannot be exported as is (Vorbis, AC-3, TS audio) — given as WAV.'},
    'path_or_attachment': {'ru': 'нужно ровно одно из двух: вложение в {argument} или путь к файлу в path.',
                           'en': 'give exactly one of the two: an attachment in {argument} or a file path in path.'},
    'yes': {'ru': 'да', 'en': 'yes'},
    'no': {'ru': 'нет', 'en': 'no'},
    'not_supported': {'ru': 'не поддержан', 'en': 'not supported'},
    'silence_line': {'ru': '{start} – {end}: {kind}', 'en': '{start} – {end}: {kind}'},
    'silence': {'ru': 'тишина', 'en': 'silence'},
    'sound': {'ru': 'звук', 'en': 'sound'},
    'measure_too_long': {'ru': 'мерить можно не больше {limit} с подряд, а отрезок — {length} с: задайте from и to '
                                '(или возьмите фрагмент audio_keep_fragment) и повторите.',
                         'en': 'at most {limit} s can be measured at once, the fragment is {length} s: give from and '
                               'to (or take a fragment with audio_keep_fragment) and try again.'},
    'sound_too_long': {'ru': '{name}: {length} с — сравнивать и сводить можно звуки не длиннее {limit} с; возьмите '
                              'фрагмент audio_keep_fragment.',
                       'en': '{name}: {length} s — only sounds up to {limit} s can be compared or summarized; take a '
                             'fragment with audio_keep_fragment.'},
    'analysis_limit': {'ru': 'для анализа доступно не больше {limit} с. Выберите более короткий фрагмент.',
                       'en': 'at most {limit} s can be analyzed. Choose a shorter fragment.'},
    'empty_fragment': {'ru': 'отрезок from…to пуст: звук длится {length} с.',
                       'en': 'the from…to fragment is empty: the sound is {length} s long.'},
    'mono_no_stereo': {'ru': 'stereo: звук моно (один канал) — стерео-картины нет.',
                       'en': 'stereo: the sound is mono (one channel) — there is no stereo picture.'},
    'no_channel': {'ru': 'канала {channel} нет: у звука каналов {count} (номера с 0).',
                   'en': 'there is no channel {channel}: the sound has {count} channels (numbered from 0).'},
    'exactly_two': {'ru': 'сравниваются ровно два звука, получено {count}.',
                    'en': 'exactly two sounds are compared, got {count}.'},
    'too_many_sounds': {'ru': 'звуков {count}, в одной сводке — не больше {limit}.',
                        'en': '{count} sounds, at most {limit} in one summary.'},
    'spectrum_head': {'ru': 'доминирующая частота: {dominant} Гц; спектр (Гц: дБ):',
                      'en': 'dominant frequency: {dominant} Hz; spectrum (Hz: dB):'},
    'spectrum_no_dominant': {'ru': 'Доминирующая частота не найдена. Спектр (Гц: дБ).',
                             'en': 'No dominant frequency found. Spectrum (Hz: dB).'},
}


def language():
    found, value = state.CTX.kernel_global_try_get_atomic(LANGUAGE_VARIABLE)
    return value if found and value in ('ru', 'en') else DEFAULT_LANGUAGE


def text(key, **values):
    entry = TEXTS[key]
    return entry.get(language(), entry[DEFAULT_LANGUAGE]).format(**values)
