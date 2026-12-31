// SPDX-License-Identifier: Apache-2.0
// Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
/* КОМАНДЫ ГРАФА в полосе кнопок над графом: «общий план», «упорядочить всё», «ориентация укладки».

   Кнопки ничего не знают о движке: они говорят в шину (Bus.emit), граф исполняет (graph-view.js). Так кнопки
   можно поставить куда угодно (меню, горячие клавиши, палитра команд), а граф может быть не создан — тогда команда
   просто никому не адресована.

   - 'graph.overview' — камера плавно летит на общий план (engine.flyTo([]) — вписать все цели).
   - 'graph.arrange'  — упорядочить всё: движок пересчитывает укладку и ставит ВСЕ цели (не факт) на укладочные
     координаты (engine.arrange(false): пины сняты, стабилизация выключена, пока факт не догонит цели), затем —
     общий план по уже новым целям. Оторванные ноды (настройка «Оторвать от родителя», патч 32) встают на место
     укладки и остаются оторванными; с Shift — { keepDetached: true }: оторванные не трогаются.

   - 'graph.orient' — переключить ориентацию укладки: 'h' (дети справа) ↔ 'v' (дети снизу); движок сам упорядочивает и
     показывает общий план (патч 33). Текущая — состояние шины 'graphOrientation' { kind: 'orientation', id: 'h' | 'v' };
     выбор помнится у человека (localStorage — удобство одного браузера), ставит его граф при создании (graph-view.js).

   - 'graph.director' — режиссёр-оператор вкл / выкл (director.js); состояние шины 'graphDirector'.
   - 'graph.story' — субтитры режиссёра: «рассказ» о системе / только «события» (commentary/commentator.js); состояние
     'graphStory'. Ручка отладочная — кнопка в приборе «Поток» консоли (views/console/stream-view.js), не в полосе.

   Регистрировать до сборки раскладки (раскладка рисует слоты при сборке). */

import { Registry } from '../../core/registry.js';
import { Bus } from '../../core/bus.js';
import { iconButton } from '../../app/icon-button.js';
import { graphTexts, directorTexts } from './texts.js';

export const GRAPH_OVERVIEW = 'graph.overview';
export const GRAPH_ARRANGE = 'graph.arrange';
export const GRAPH_ORIENT = 'graph.orient';
export const GRAPH_ORIENTATION = 'graphOrientation';   // состояние шины
// команда: погасить анимацию графа этого окна на HOLD_ANIMATION_MS от последней команды (вкладка модуля мотает запись,
// api.graph.holdAnimation); обратно включает только таймер привязки графа — парной «включи» нет
export const GRAPH_HOLD_ANIMATION = 'graph.holdAnimation';
export const GRAPH_DIRECTOR = 'graph.director';       // команда: режиссёр вкл / выкл
export const GRAPH_DIRECTOR_ON = 'graphDirector';      // состояние шины { kind: 'director', id: 'on' | 'off' }
export const GRAPH_STORY = 'graph.story';              // команда: субтитры режиссёра «рассказ» / «события»
export const GRAPH_STORY_ON = 'graphStory';            // состояние шины { kind: 'story', id: 'on' | 'off' }
const ORIENT_KEY = 'intergentum.graph.orientation';

// ориентация, выбранная человеком в этом браузере: 'h' | 'v'; не выбирал — дети снизу (владелец, 29.10)
export function savedOrientation() { try { return localStorage.getItem(ORIENT_KEY) === 'h' ? 'h' : 'v'; } catch (e) { return 'v'; } }
export function saveOrientation(o) { try { localStorage.setItem(ORIENT_KEY, o === 'v' ? 'v' : 'h'); } catch (e) { /* без памяти */ } }

export function contributeGraphCommands(barKey) {
  Registry.contribute('bar:' + barKey + ':end', { id: 'graph.overview', order: 20, render(host) {
    return host.appendChild(iconButton('src/icons/overview.svg', graphTexts.overview, () => Bus.emit(GRAPH_OVERVIEW, null, 'command'), 'graph'));
  } });
  Registry.contribute('bar:' + barKey + ':end', { id: 'graph.arrange', order: 21, render(host) {
    return host.appendChild(iconButton('src/icons/arrange.svg', graphTexts.arrange, (e) => Bus.emit(GRAPH_ARRANGE, { keepDetached: !!(e && e.shiftKey) }, 'command'), 'graph'));
  } });
  // значок (владелец, 15.10.2026): уголок, внутри дуга, стрелка на её конце — куда повернётся граф по щелчку (растёт
  // вправо — стрелка к вертикальной стороне, вниз — к горизонтальной). Вторая позиция — зеркало по диагонали уголка:
  // при смене значок переворачивается вокруг диагонали (CSS, app.css); подсказка — что будет по щелчку
  // режиссёр-оператор (director.js): камера сама обозревает работу агентов и тулов; нажата — работает. Значок — телевизор
  // со звёздочкой: «шоу» (владелец, 30.10; камера — у модуля записи)
  Registry.contribute('bar:' + barKey + ':end', { id: 'graph.director', order: 23, render(host) {
    const b = iconButton('src/icons/show.svg', directorTexts.button, () => Bus.emit(GRAPH_DIRECTOR, null, 'command'), 'graph');
    b.classList.add('shell-btn--toggle');
    const sync = () => { const v = Bus.get(GRAPH_DIRECTOR_ON); b.setAttribute('aria-pressed', v && v.id === 'on' ? 'true' : 'false'); };
    sync();
    const off = Bus.watch(GRAPH_DIRECTOR_ON, sync);
    host.appendChild(b);
    return { destroy() { off(); b.destroy(); } };
  } });
  Registry.contribute('bar:' + barKey + ':end', { id: 'graph.orient', order: 22, render(host) {
    const b = iconButton('src/icons/layout-turn.svg', graphTexts.orientToDown, () => Bus.emit(GRAPH_ORIENT, null, 'command'), 'graph');
    b.classList.add('shell-btn--orient');
    const sync = () => {
      const cur = Bus.get(GRAPH_ORIENTATION), v = (cur ? cur.id : savedOrientation()) === 'v';
      b.toggleAttribute('data-down', v);
      b.setTitle(v ? graphTexts.orientToRight : graphTexts.orientToDown);
    };
    sync();
    const off = Bus.watch(GRAPH_ORIENTATION, sync);
    host.appendChild(b);
    return { destroy() { off(); b.destroy(); } };
  } });
}
