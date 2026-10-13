# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Менеджер блоков (010 §4–§5, 040 §6.2): одна точка импорта модели, ошибок, блока и менеджера."""
from kernel.blocks.block import LEVEL_BLOCK, ByteBlock
from kernel.blocks.hold import BodyHold
from kernel.blocks.errors import (BlockCategoryError, BlockCorruptedError, BlockError, BlockFingerprintError,
                                  BlockLinkedFileError,
                                  BlockRangeError, BlockReadError, BlockSourceError, BlockStateError,
                                  BlockSwapFileError, BlockWatchLimitError)
from kernel.blocks.manager import KernelBlockManager, normalize_path
from kernel.blocks.model import (ALWAYS_COLD, ALWAYS_HOT, CATEGORIES, CHANGING, COLD, FILE_LINK, FILE_READING,
                                 FILE_SWAP, HOT, PLACEMENT_FOREIGN_FILE, PLACEMENT_IN_MEMORY,
                                 PLACEMENT_OWN_FILE, PLACEMENT_REMOTE, PLACEMENTS, TEMPERATURES, BodyLocation, CycleReport,
                                 FileBacking, FileUse, FullBody, Header, RemoteSource, SwapState, TemperatureOutcome)

__all__ = [
    'KernelBlockManager', 'ByteBlock', 'BodyHold', 'Header', 'FullBody', 'HOT', 'COLD', 'TEMPERATURES',
    'ALWAYS_HOT', 'CHANGING', 'ALWAYS_COLD', 'CATEGORIES', 'FILE_SWAP', 'FILE_LINK', 'FILE_READING',
    'FileBacking', 'FileUse', 'TemperatureOutcome', 'SwapState', 'CycleReport', 'BodyLocation',
    'PLACEMENT_IN_MEMORY', 'PLACEMENT_OWN_FILE', 'PLACEMENT_FOREIGN_FILE', 'PLACEMENT_REMOTE', 'PLACEMENTS',
    'RemoteSource', 'LEVEL_BLOCK', 'normalize_path',
    'BlockError', 'BlockFingerprintError', 'BlockRangeError', 'BlockCorruptedError', 'BlockCategoryError', 'BlockSourceError',
    'BlockStateError', 'BlockReadError', 'BlockSwapFileError', 'BlockLinkedFileError', 'BlockWatchLimitError',
]
