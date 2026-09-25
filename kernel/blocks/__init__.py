# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Менеджер блоков (010 §4–§5, 040 §6.2): одна точка импорта модели, ошибок, блока и менеджера."""
from kernel.blocks.block import LEVEL_BLOCK, ByteBlock
from kernel.blocks.errors import (BlockCategoryError, BlockCorruptedError, BlockError, BlockLinkedFileError,
                                  BlockRangeError, BlockReadError, BlockSourceError, BlockStateError,
                                  BlockSwapFileError, BlockWatchLimitError)
from kernel.blocks.manager import ACT_NAMES, MEMORY_ACT_NAME, KernelBlockManager, normalize_path
from kernel.blocks.model import (ALWAYS_COLD, ALWAYS_HOT, CATEGORIES, CHANGING, COLD, FILE_LINK, FILE_READING,
                                 FILE_SWAP, HOT, NOT_IN_RAM, TEMPERATURES, CycleReport, FileBacking, FileUse,
                                 FullBody, Header, SwapState, TemperatureOutcome)

__all__ = [
    'KernelBlockManager', 'ByteBlock', 'Header', 'FullBody', 'NOT_IN_RAM', 'HOT', 'COLD', 'TEMPERATURES',
    'ALWAYS_HOT', 'CHANGING', 'ALWAYS_COLD', 'CATEGORIES', 'FILE_SWAP', 'FILE_LINK', 'FILE_READING',
    'FileBacking', 'FileUse', 'TemperatureOutcome', 'SwapState', 'CycleReport', 'LEVEL_BLOCK', 'ACT_NAMES',
    'MEMORY_ACT_NAME', 'normalize_path',
    'BlockError', 'BlockRangeError', 'BlockCorruptedError', 'BlockCategoryError', 'BlockSourceError',
    'BlockStateError', 'BlockReadError', 'BlockSwapFileError', 'BlockLinkedFileError', 'BlockWatchLimitError',
]
