"""Pydantic-independent models for Tigrbl."""

from importlib.metadata import PackageNotFoundError as _PackageNotFoundError
from importlib.metadata import version as _distribution_version

from .config import ConfigDict, ModelConfig
from .errors import ErrorDetails, ModelUserError, ValidationError
from .factory import create_model
from .fields import AliasChoices, Field, FieldInfo, PydanticUndefined, Undefined
from .mixins import JsonMixin, SerdeMixin, TomlMixin, YamlMixin
from .model import BaseModel, Model
from .root import RootModel
from .validators import field_validator, model_validator

try:
    __version__ = _distribution_version("tigrbl_model")
except _PackageNotFoundError:
    # Source-only checkouts do not have installed distribution metadata.
    import tomllib as _tomllib
    from pathlib import Path as _Path

    with (_Path(__file__).resolve().parents[1] / "pyproject.toml").open("rb") as _manifest:
        __version__ = _tomllib.load(_manifest)["project"]["version"]

__all__ = [
    "AliasChoices",
    "BaseModel",
    "ConfigDict",
    "ErrorDetails",
    "Field",
    "FieldInfo",
    "JsonMixin",
    "Model",
    "ModelConfig",
    "ModelUserError",
    "PydanticUndefined",
    "RootModel",
    "SerdeMixin",
    "TomlMixin",
    "Undefined",
    "ValidationError",
    "YamlMixin",
    "create_model",
    "field_validator",
    "model_validator",
]
