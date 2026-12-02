<!-- SPDX-License-Identifier: CC-BY-4.0 -->
<!-- Copyright (c) 2026 Dmitry Moskvin (VBDUnit) -->
# Intergentum secure harness

<p align="center"><sub><a href="README.md">English</a> · <a href="README.ru.md">Русский</a> · <a href="README.zh-CN.md">简体中文</a> · <b>Español</b> · <a href="README.hi.md">हिन्दी</a> · <a href="README.ja.md">日本語</a> · <a href="README.de.md">Deutsch</a> · <a href="README.fr.md">Français</a> · <a href="README.pt-BR.md">Português (Brasil)</a> · <a href="README.pl.md">Polski</a></sub></p>

**Intergentum es un sistema modular para trabajar con un enjambre de agentes de IA.** Conecta un modelo y trabaja con los agentes en la interfaz web integrada, o incorpora Intergentum a tu aplicación. Para ejecutarlo basta con la biblioteca estándar de Python.

**Versión alfa**

[**Inicio rápido**](#inicio-rápido) · [Trabajo con el enjambre](#trabajo-con-el-enjambre) · [Multimodalidad](#multimodalidad) · [Seguridad](#seguridad) · [Depuración](#pausa-depuración-y-rebobinado) · [Integración](#módulos-e-integración)

![Creación de agentes y asignación de habilidades en el lienzo](assets/swarm.webp)

## Inicio rápido

Para arrancar necesitas **Python 3.11 o posterior**. No hacen falta paquetes de terceros.

Instala Intergentum desde PyPI y ejecútalo en la terminal.

```sh
pip install intergentum
intergentum
```

<details>
<summary><b>Ejecutar desde el código fuente</b></summary>

Descarga el repositorio.

| Plataforma | Inicio desde la raíz del repositorio |
|---|---|
| Windows | Haz doble clic en `launch.bat` |
| macOS | Abre `launch.command` |
| Linux | Ejecuta `./launch.sh` |

</details>

La interfaz web se abre en tu navegador.

1. En el panel **Files and settings**, selecciona `inference`. En el panel derecho, conecta un modelo local o un proveedor de IA en la nube.
2. Arrastra el lienzo con el botón izquierdo o central del ratón y usa la rueda para acercar o alejar la vista. En el panel **Hello!**, pulsa **Create agent** y escríbele al nuevo agente en el chat.

De forma predeterminada, el primer agente es un conserje. Recibe la tarea y elige subagentes con los roles y las habilidades que requiere.

## Trabajo con el enjambre

**Cada agente del lienzo es un chat.** Mientras trabaja, en su historial aparecen mensajes, llamadas a herramientas y resultados. Escribe en el campo de mensaje para hablar directamente con el conserje o con cualquiera de sus subagentes.

Cuando un agente llama a una herramienta o crea un subagente, aparece un nodo en el lienzo. Aleja la vista para ver todo el equipo. Haz doble clic en un nodo para acercarte y leer la conversación, examinar una imagen u hojear un documento terminado.

Intergentum incluye roles y habilidades para investigar fuentes, preparar documentos y trabajar con contenido multimedia y 3D. Un agente puede reunir material para un informe y otro puede maquetar el documento y revisar las páginas. También puedes formar un equipo a mano. Crea agentes, arrastra roles y habilidades desde la paleta y conecta a quienes necesiten intercambiar mensajes.

<details>
<summary><b>Conexiones entre agentes y salas</b></summary>

El árbol muestra quién creó cada nodo. Sobre él puedes establecer conexiones para el intercambio de mensajes. Una conexión concede permiso para llamar a `send_message` con un destinatario concreto. Un grafo definido de antemano y los subagentes que se crean sobre la marcha pueden coexistir en una misma tarea.

Puedes colocar un equipo en una sala aparte. Desde fuera, la sala aparece como una sola herramienta con su propio historial de mensajes. Dentro cuenta con sus propios agentes y herramientas. Las salas pueden anidarse.

</details>

## Multimodalidad

El núcleo permite combinar texto y datos binarios en un mismo mensaje. Un documento, una imagen, un fragmento de audio o un modelo 3D pueden aparecer en el historial junto a la tarea. Las herramientas procesan esos datos y devuelven el resultado al chat.

![Un agente renderiza una escena y recibe la imagen de una radio](assets/render.webp)

| Datos | Qué puedes pedirle a un agente |
|---|---|
| Imágenes y animaciones | Recortar una imagen, comprobar la exposición con un histograma o crear una animación |
| Documentos y hojas de cálculo | Leer un PDF, extraer datos de un XLSX o maquetar un informe DOCX o una presentación PPTX |
| Archivos comprimidos | Examinar un ZIP o RAR y extraer los documentos seleccionados |
| Vídeo y audio | Crear un guion gráfico con códigos de tiempo, localizar un fotograma, generar un espectrograma o recortar silencios |
| 3D y CAD | Modelar una pieza con las dimensiones indicadas, revisar su geometría y renderizarla desde varios ángulos |

![Espectrograma de los dos canales de una grabación estéreo](assets/spectrogram.webp)

<details>
<summary><b>Cómo llegan los datos al modelo</b></summary>

El núcleo elige una cadena de conversiones según las capacidades del modelo. Si un mensaje contiene un archivo STL, por ejemplo, el módulo 3D puede generar una vista de la pieza y el módulo de imágenes puede preparar un PNG para un modelo con capacidad visual. El audio puede representarse con un espectrograma, incluso en caracteres para un modelo que solo procesa texto. Las herramientas conservan acceso al archivo original.

</details>

## Seguridad

Los permisos de un agente determinan qué herramientas puede **ver** y llamar. Para cada herramienta puedes limitar los valores de los argumentos. Por ejemplo, un agente de investigación puede tener acceso a la búsqueda y el editor de un informe puede tener permiso para escribir solo en la carpeta de trabajo. Si un argumento incumple esas restricciones, Intergentum rechaza la llamada antes de que se ejecute la herramienta.

Para ejecutar código, Intergentum incluye entornos aislados para **Typhon**, un subconjunto restringido de Python. Con **TyphonLight**, los agentes pueden hacer cálculos y procesar texto. **TyphonHeavy** también da acceso a los archivos y las bibliotecas autorizados. Para comandos y canalizaciones, **SafeShell** ofrece un intérprete virtual con sus propias implementaciones de los comandos.

![Entornos aislados, permisos de herramientas y actos de interacción externa](assets/security-en.svg)

El acceso al exterior pasa por *actos*. La lectura de archivos, las peticiones de red, el inicio de procesos e incluso la consulta de la hora pasan por una pasarela común del núcleo. Las herramientas usan el mismo mecanismo para trabajar con discos virtuales y leer los adjuntos del historial como archivos.

## Pausa, depuración y rebobinado

En la pestaña **Timeline** puedes pausar todo el sistema, fijar un punto de interrupción, descargar una instantánea o iniciar una grabación. Si un agente devuelve un resultado inesperado, mueve el control deslizante al momento anterior a la llamada. El lienzo muestra qué mensajes había recibido el agente, qué le pasó a la herramienta y cuándo llegó la respuesta.

![Consulta del estado de los agentes en una grabación guardada](assets/rewind.webp)

Desplázate por la grabación para ver qué hacía el enjambre. Para reanudar el trabajo desde el fotograma seleccionado, pulsa **Return here**. Intergentum restaura su estado interno. Los cambios externos se conservan. Por ejemplo, un mensaje ya enviado sigue en manos de su destinatario.

El módulo `loop_guard` detecta repeticiones en la generación y en el historial de un agente, incluidas las llamadas repetidas a una herramienta que devuelven el mismo resultado. Según la política elegida, puede borrar el fragmento repetido, redirigir la atención del agente con un texto breve o una imagen de un gato, reiniciar el paso o detener al agente.

El módulo `idle_guard` vigila a los agentes inactivos. Comprueba a quién están esperando y cuáles pueden haber terminado sin avisar.

## Módulos e integración

Intergentum consta de un micronúcleo y módulos conectables. La interfaz web se incluye como módulo y está activada de forma predeterminada. También puedes ejecutar Intergentum como servicio o incorporarlo a una aplicación como biblioteca de Python.

Los módulos añaden herramientas, roles y habilidades, compatibilidad con formatos, conectores de modelos y elementos de la interfaz. Los módulos incluidos permiten comprimir el contexto multimodal, llevar la cuenta de los tokens y presupuestos, y registrar y restaurar el estado. Puedes elegir los módulos que necesita tu aplicación e incorporar otros propios.

Puedes configurar Intergentum desde la interfaz web o editando los archivos TOML. Para la configuración inicial, consulta las guías prácticas de [`docs_ru/guides`](https://github.com/VBDUnit/intergentum/tree/main/docs_ru/guides) o pide a tu asistente de IA que las lea. Explican cómo ejecutar Intergentum sin interfaz gráfica, cambiar los formatos admitidos, crear un módulo con herramientas y desactivar los módulos que no necesitas.

Si necesitas un módulo, una herramienta o un rol de agente personalizados, pide a tu asistente que lea los archivos `SKILL.md` correspondientes en [`.claude/skills`](https://github.com/VBDUnit/intergentum/tree/main/.claude/skills). Allí se explican las convenciones de desarrollo para ampliar Intergentum.

**Una instancia de Intergentum también puede actuar como herramienta.** Por ejemplo, puedes reunir un equipo de investigación en una instancia aparte y llamarlo como una sola herramienta que recibe una pregunta y devuelve un informe. La integración con MCP funciona en ambos sentidos. Intergentum puede usar herramientas externas y ofrecer las suyas.

[Documentación en ruso](https://github.com/VBDUnit/intergentum/tree/main/docs_ru) · [Concepto](https://github.com/VBDUnit/intergentum/tree/main/docs_ru/canon/concept) · [Arquitectura](https://github.com/VBDUnit/intergentum/tree/main/docs_ru/canon/architecture) · [Módulos](https://github.com/VBDUnit/intergentum/tree/main/modules)

## Autoría y licencia de ИНТЕРГЕНТУМ (INTERGENTUM)

El autor del sistema es Dmitry Moskvin (VBDUnit).

[Artículo sobre Intergentum en Habr (en ruso)](https://habr.com/ru/articles/1105070/)

El código se distribuye bajo la licencia [Apache 2.0](https://github.com/VBDUnit/intergentum/blob/main/LICENSE) y la documentación bajo [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
