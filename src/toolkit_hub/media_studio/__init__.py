"""Local Media Studio domain module (media objects, partitioning, merging)."""

from .repository import MediaRepository
from .routes import media_bp
from .service import MediaStudioService
from .strategies import (
    AudioMergeStrategy,
    AudioPartitionStrategy,
    LosslessVideoMergeStrategy,
    MergeStrategy,
    MixedResolutionVideoMergeStrategy,
    PartitionStrategy,
    VideoPartitionStrategy,
    parse_timestamp_to_seconds,
    select_merge_strategy,
    select_partition_strategy,
)

__all__ = [
    "AudioMergeStrategy",
    "AudioPartitionStrategy",
    "LosslessVideoMergeStrategy",
    "MediaRepository",
    "MediaStudioService",
    "MergeStrategy",
    "MixedResolutionVideoMergeStrategy",
    "PartitionStrategy",
    "VideoPartitionStrategy",
    "media_bp",
    "parse_timestamp_to_seconds",
    "select_merge_strategy",
    "select_partition_strategy",
]
