# -*- coding: utf-8 -*-
# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
# external-environment
"""Команда SafeShell `blender` — маска Blender 4.2 без Python.

**Почему без Python.** Скрипт `blender -b -P x.py` — это код bpy. Код здесь исполняет
язык TyphonHeavy с фасадом ThreeD (маски `bpy`, `bmesh`, `mathutils`), а запустить язык из
команды оболочки SafeShell не может (у движка команд нет двери к исполнителю языка). Такая
сборка Blender в природе есть — `WITH_PYTHON=OFF`, — и отвечает она ровно так: версия,
справка, а на `-P` и `--python-expr` — что Python в сборке нет. Строка после — рецепт: тот же
скрипт идёт в инструмент кода, с пакетом ThreeD.

**Файлы.** Blender открывает только `.blend`; `.glb`, `.obj`, `.stl` на входе — «File format
is not supported», как у настоящего. `.blend` здесь не читается ничем (формат закрытый,
кодека нет). Для `.m3d` подсказываем `m3d.load`, для `.sat` — `m3d.import_file`.

**Кто что делает.**

    рабочий процесс   разбор аргументов, весь вывод
    сторона хозяина   только сведения о файле (есть ли)
"""

from __future__ import annotations

import posixpath

from safeshell.declaration import Flag, command, host, main
from safeshell.executor import CommandFailure


ВЕРСИЯ = ("Blender 4.2.0\n"
          "\tbuild date: 2024-07-16\n"
          "\tbuild time: 06:29:34\n"
          "\tbuild commit date: 2024-07-15\n"
          "\tbuild commit time: 11:48\n"
          "\tbuild hash: a51f293548ad\n"
          "\tbuild branch: blender-v4.2-release\n"
          "\tbuild platform: Linux\n"
          "\tbuild type: Release\n"
          "\tbuild c flags: -Wall -Wcast-align -Werror=implicit-function-declaration "
          "-Werror=return-type -Werror=vla -Wstrict-prototypes -Wmissing-prototypes "
          "-fuse-ld=gold -O2 -DNDEBUG\n"
          "\tbuild link flags: -Wl,--gc-sections -fuse-ld=gold\n"
          "\tbuild system: CMake\n")

ШАПКА = "Blender 4.2.0 (hash a51f293548ad built 2024-07-16 06:29:34)\n"

РЕЦЕПТ = ("This Blender build has no Python. Use the code tool run_python or run_python_file "
          "with package ThreeD. Import bpy, bmesh or mathutils as needed. "
          "m3d.measure(obj) reports volume, area and method. "
          "For a saved scene use analyze_model for diagnostics and render_scene to render.\n")

СПРАВКА = (
    "Blender 4.2.0\n"
    "Usage: blender [args ...] [file] [args ...]\n"
    "\n"
    "Render Options:\n"
    "-b, --background\n"
    "\tRun in background (often used for UI-less rendering).\n"
    "-a, --render-anim\n"
    "\tRender frames from start to end (inclusive).\n"
    "-f, --render-frame <frame>\n"
    "\tRender frame <frame> and save it.\n"
    "-o, --render-output <path>\n"
    "\tSet the render path and file name.\n"
    "-E, --engine <engine>\n"
    "\tSpecify the render engine.\n"
    "-F, --render-format <format>\n"
    "\tSet the render format.\n"
    "\n"
    "Python Options:\n"
    "-P, --python <filepath>\n"
    "\tRun the given Python script file.\n"
    "--python-expr <expression>\n"
    "\tRun the given expression as a Python script.\n"
    "--python-exit-code <code>\n"
    "\tSet the exit-code in [0..255] to exit if a Python exception is raised.\n"
    "\n"
    "Misc Options:\n"
    "--factory-startup\n"
    "\tSkip reading the startup.blend in the users home directory.\n"
    "-noaudio\n"
    "\tForce sound system to None.\n"
    "-h, --help\n"
    "\tPrint this help text and exit.\n"
    "-v, --version\n"
    "\tPrint Blender version and exit.\n"
    "--\n"
    "\tEnd option processing, following arguments passed unchanged. Access via Python's "
    "'sys.argv'.\n")

СЦЕНЫ = {".glb", ".gltf", ".obj", ".stl", ".ply", ".fbx", ".dae", ".usd", ".usdc", ".usda",
         ".abc", ".3ds", ".x3d", ".3mf", ".dxf"}


@command(
    "blender",
    description="Blender 4.2 in the background (no Python in this build): --version, --help. "
                "Python scripts (-P script.py) run in the code tool with bpy instead.",
    result_codes=(0, 1),
    flags=[
        Flag("-b", "--background", param="background", description="Run without a window"),
        Flag("-P", "--python", param="python", takes_value=True, repeatable=True,
             description="Run a Python script file"),
        Flag("--python-expr", param="python_expr", takes_value=True, repeatable=True,
             description="Run a Python expression"),
        Flag("--python-text", param="python_text", takes_value=True,
             description="Run a text block of the .blend file"),
        Flag("--python-exit-code", param="python_exit_code", takes_value=True,
             description="Exit code on a Python exception"),
        Flag("-o", "--render-output", param="render_output", takes_value=True,
             description="Render path"),
        Flag("-F", "--render-format", param="render_format", takes_value=True,
             description="Render format"),
        Flag("-f", "--render-frame", param="render_frame", takes_value=True,
             description="Render one frame"),
        Flag("-a", "--render-anim", param="render_anim", description="Render the animation"),
        Flag("-E", "--engine", param="engine", takes_value=True, description="Render engine"),
        Flag("-x", "--use-extension", param="use_extension", takes_value=True,
             description="Add the file extension"),
        Flag("-s", "--frame-start", param="frame_start", takes_value=True,
             description="First frame"),
        Flag("-e", "--frame-end", param="frame_end", takes_value=True, description="Last frame"),
        Flag("-t", "--threads", param="threads", takes_value=True, description="Threads"),
        Flag("--factory-startup", param="factory_startup",
             description="Skip the user startup file"),
        Flag("-noaudio", param="noaudio", description="No sound"),
        Flag("-h", "--help", param="show_help", description="Print the help text"),
        Flag("-v", "--version", param="version", description="Print the version"),
    ],
)
class Blender:
    @main
    async def run(self, ctx, *words, background=False, python=None, python_expr=None,
                  python_text=None, python_exit_code=None, render_output=None,
                  render_format=None, render_frame=None, render_anim=False, engine=None,
                  use_extension=None, frame_start=None, frame_end=None, threads=None,
                  factory_startup=False, noaudio=False, show_help=False, version=False):
        if version:
            ctx.write(ВЕРСИЯ)
            return 0
        if show_help:
            ctx.write(СПРАВКА)
            return 0
        вывод = []
        if engine is not None and engine not in ("CYCLES", "BLENDER_EEVEE", "BLENDER_EEVEE_NEXT",
                                                 "BLENDER_WORKBENCH", "help"):
            ctx.write_error("Error: engine not found '%s'\n" % engine)
            ctx.write(ШАПКА + "\nBlender quit\n")
            return 1
        вывод.append(ШАПКА)
        # ⚠ После `--` — аргументы скрипта (sys.argv), не файлы Blender.
        слова = list(words)
        if "--" in слова:
            слова = слова[:слова.index("--")]
        файлы = [w for w in слова if not w.startswith("-")]
        код = 0
        for путь in файлы:
            расш = posixpath.splitext(путь)[1].lower()
            есть = await ctx.channel.call("exists", путь)
            if not есть:
                ctx.write_error('Error: Cannot read file "%s": No such file or directory\n'
                                % путь)
                код = 1
            elif расш == ".m3d":
                ctx.write_error('Error: Open the editable scene in the code tool with ThreeD: m3d.load(%r).\n'
                                % путь)
                код = 1
            elif расш == ".sat":
                ctx.write_error('Error: Import SAT in the code tool with ThreeD: m3d.import_file(%r).\n'
                                % путь)
                код = 1
            elif расш in СЦЕНЫ:
                ctx.write_error('Error: Cannot read file "%s": File format is not supported\n'
                                % путь)
                if расш in (".glb", ".gltf"):
                    вывод.append("Use bpy.ops.import_scene.gltf(filepath=%r) in the code tool with ThreeD.\n" % путь)
                elif расш in (".obj", ".stl", ".ply", ".3ds", ".3mf", ".dxf"):
                    вывод.append("Use import_model or m3d.import_file(%r) in the code tool with ThreeD.\n" % путь)
                else:
                    вывод.append("ThreeD cannot read this format. Convert to GLB or OBJ first.\n")
                код = 1
            elif расш == ".blend":
                ctx.write_error('Error: Cannot read file "%s": the .blend file was saved by a '
                                'build this one cannot read\n' % путь)
                вывод.append("Keep scenes as .m3d (m3d.save) or exchange them as .glb.\n")
                код = 1
            else:
                ctx.write_error('Error: Cannot read file "%s": File format is not supported\n'
                                % путь)
                код = 1
        скрипты = list(python or []) + list(python_expr or [])
        if python_text is not None:
            скрипты.append(python_text)
        for путь in python or []:
            есть = await ctx.channel.call("exists", путь)
            if not есть:
                ctx.write_error("Error: Cannot read file '%s': No such file or directory\n"
                                % путь)
                код = 1
        if скрипты:
            ctx.write_error("Error: Python is not available in this build "
                            "(compiled without WITH_PYTHON)\n")
            вывод.append(РЕЦЕПТ)
            код = 1
        if render_frame is not None or render_anim:
            if not файлы:
                ctx.write_error("Error: Cannot render, no scene loaded\n")
                код = 1
        вывод.append("\nBlender quit\n")
        ctx.write("".join(вывод))
        return код

    @host("exists")
    async def есть(self, access, путь):
        try:
            св = access.info(путь)
        except (FileNotFoundError, PermissionError):
            return False
        return св is not None and not св.get("directory")
