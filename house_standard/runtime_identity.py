import os


def is_testing_lane() -> bool:
    return os.environ.get("PLATFORM_INSTANCE") == "testing"
