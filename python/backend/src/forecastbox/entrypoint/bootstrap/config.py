"""Config related utilities"""

import copy
import json
import logging
import logging.config
import os
from typing import cast

import pydantic
from cascade.executor.config import logging_config

logger = logging.getLogger(__name__)


def setup_process(stdout: bool = True, log_path: str | None = None) -> None:
    """Invoke at the start of each new process and configure its logging handlers."""

    # the logging config by default assumes stdout handler -- we need to pop it if stdout=False,
    # and we need to include the filehandler if log_path is not None
    config = copy.deepcopy(logging_config)
    handlers = config["loggers"][""]["handlers"]  # ty:ignore # we implicitly rely on this key
    handlers_config = config["handlers"]
    if not stdout:
        handlers_config.pop("default")
        handlers.remove("default")
    if log_path is not None:
        handlers_config["file"] = {  # ty:ignore # we implicitly rely on this key
            "formatter": "default",
            "class": "logging.FileHandler",
            "filename": log_path,
        }
        handlers.append("file")
    logging.config.dictConfig(config)


def export_recursive(dikt: dict, delimiter: str, prefix: str) -> None:
    for k, v in dikt.items():
        if isinstance(v, dict):
            export_recursive(v, delimiter, f"{prefix}{k}{delimiter}")
        else:
            if isinstance(v, pydantic.SecretStr):
                v = v.get_secret_value()
            if isinstance(v, (list, set)):
                v = json.dumps(list(v))
            if v is not None:
                os.environ[f"{prefix}{k}"] = str(v)
