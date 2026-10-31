LOGGING_CONFIG = {
    "version": 1,

    "disable_existing_loggers": False,

    "formatters": {
        "detailed": {
            "()": "colorlog.ColoredFormatter",
            "format": (
                "%(log_color)s"
                "%(asctime)s | %(levelname)s | "
                "File \"%(pathname)s\", line %(lineno)d | %(message)s"
                "%(reset)s"
            ),
            "log_colors": {
                "DEBUG": "cyan",
                "INFO": "green",
                "WARNING": "yellow",
                "ERROR": "red",
                "CRITICAL": "bold_red",
            },
        },
    },

    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "level": "DEBUG",
            "formatter": "detailed",
            "stream": "ext://sys.stdout",
        },
    },

    "loggers": {
        "BaseLogger": {
            "level": "DEBUG",
            "handlers": ["console"],
            "propagate": False,
        },
        "MemoryLogger": {
            "level": "INFO",
            "handlers": ["console"],
            "propagate": False,
        },
        "TimeLogger": {
            "level": "INFO",
            "handlers": ["console"],
            "propagate": False,
        },
    },

    "root": {
        "level": "INFO",
        "handlers": ["console"],
    },
}

ENABLE_TIME_LOGGER = False
# Полная трассировка исключений в логах; по умолчанию выключена: в ней бывают персональные данные
FULL_EXCEPTION_LOG = False
