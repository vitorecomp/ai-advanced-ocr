"""Shared constants and schema enums for ocrbench."""

HARNESS_VERSION = "1"
SCHEMA_VERSION = 1
DEFAULT_SPENDING_LIMIT_USD = 1000.0
DEFAULT_REFERENCE_REGION = "us-central1"
DEFAULT_REGIONS: tuple[str, ...] = (
    "us-central1",
    "us-east1",
    "us-east4",
    "us-west1",
    "us-west4",
    "europe-west4",
)

VALID_MODEL_KINDS = ("ocr_vlm", "pipeline", "cpu_classic", "general_vlm")
VALID_DATASET_KINDS = ("public", "private", "synthetic", "probe")
VALID_COMMERCIAL_USE = ("yes", "restricted", "no")
VALID_TEST_KINDS = ("accuracy", "speed", "probe")
VALID_RESULT_STATUSES = ("finished", "failed_permanent")
VALID_FAILURE_CATEGORIES = (
    "oom",
    "unsupported_shape",
    "model_error",
    "crashed",
    "timeout_exceeded",
    "bad_output",
)
VALID_PRICE_TIERS = ("on_demand", "flex_start", "spot", "cud_1y", "cud_3y")
VALID_PAGE_STATUSES = ("ok", "failed", "cutoff", "looped")
SWEEP_CONCURRENCIES = (1, 2, 4, 8, 16, 32, 64)
SECONDS_PER_HOUR = 3600.0

MAX_CRASH_ATTEMPTS = 2
MAX_RESUME_ATTEMPTS = 6
SPEED_MAX_FAILED_PAGE_RATIO = 0.01

DUPLICATE_ACCURACY_TOLERANCE = 1.5
DUPLICATE_SPEED_REL_TOLERANCE = 0.10
