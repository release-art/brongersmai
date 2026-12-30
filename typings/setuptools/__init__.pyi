"""The part of setuptools that we use: its own types leave much of it unknown."""

from collections.abc import Mapping

from setuptools import errors as errors

class Extension:
    name: str
    sources: list[str]
    depends: list[str]
    extra_objects: list[str]
    extra_compile_args: list[str]
    extra_link_args: list[str]
    def __init__(
        self,
        name: str,
        sources: list[str],
        *,
        depends: list[str] = ...,
        define_macros: list[tuple[str, str | None]] = ...,
        py_limited_api: bool = ...,
    ) -> None: ...

class Distribution:
    def __init__(self, attrs: Mapping[str, object]) -> None: ...
