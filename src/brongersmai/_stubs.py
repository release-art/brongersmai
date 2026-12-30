"""Write type stubs from what the build's own program, `glue/stubs.blood`, prints about an extension."""

import builtins
import keyword
import re
import textwrap
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from functools import partial

# A string, a type of the extension in braces, or a name.
_TOKEN = re.compile(r'"[^"]*"|\{([^}]*)\}|[^\W\d][\w.]*')
_PROPERTY = ("getter", "setter", "deleter")
# The parameters of the built-in types that need some, for a class that derives from one.
_GENERIC = {
    "dict": "[typing.Any, typing.Any]",
    "frozenset": "[typing.Any]",
    "list": "[typing.Any]",
    "set": "[typing.Any]",
    "tuple": "[typing.Any, ...]",
}


@dataclass(frozen=True, slots=True, kw_only=True)
class _Parameter:
    """A parameter, or one of the markers `*` and `/`, which have no hint."""

    name: str
    default: str = ""
    hint: str = ""


@dataclass(frozen=True, slots=True, kw_only=True)
class _Function:
    kind: str
    awaited: bool  # an asynchronous generator isn't
    name: str
    doc: str
    parameters: Sequence[_Parameter]
    result: str


@dataclass(frozen=True, slots=True, kw_only=True)
class _Scope:
    """A module, a class, or a variant of an enum with its `fields`. A later member replaces an earlier one."""

    name: str
    doc: str
    base: str = "object"
    fields: Sequence[str] = ()
    functions: dict[str, _Function] = field(default_factory=dict[str, _Function])
    properties: dict[str, dict[str, _Function]] = field(default_factory=dict[str, dict[str, _Function]])
    classes: dict[str, "_Scope"] = field(default_factory=dict[str, "_Scope"])

    def has(self, name: str) -> bool:
        return name in self.functions or name in self.properties or name in self.classes


@dataclass(frozen=True, slots=True, kw_only=True)
class _Type:
    """A type that only the stubs have: an object, a dict, or one of several types."""

    kind: str
    name: str
    parts: Sequence[tuple[str, str]]


@dataclass(frozen=True, slots=True, kw_only=True)
class _Extension:
    package: str
    modules: Sequence[_Scope]
    types: Sequence[_Type]
    names: dict[str, str]  # for what a hint has in braces


def stubs(package: str, described: str) -> dict[str, str]:
    """The stub of each module of an extension, by the module's name. The extension's own has none."""
    extension = _read(package, described)
    return {module.name: _Writer(extension, module).write() for module in extension.modules}


def _read(package: str, described: str) -> _Extension:
    spec, hints, types = (iter(part.split("\0")) for part in described.split("\1"))
    modules: list[_Scope] = []
    names: dict[str, str] = {}
    scope = enclosing = _Scope(name="", doc="")
    for kind in iter(partial(next, spec), ""):
        if kind == "module":
            scope = _Scope(name=next(spec), doc=next(spec))
            modules.append(scope)
        elif kind == "error":
            next(spec)
            error = _Scope(name=next(spec), base=next(spec), doc=next(spec))
            modules[-1].classes[error.name] = error
        elif kind == "class":
            path, name, doc, base = next(spec), next(spec), next(spec), next(spec)
            list(_until_empty(spec))  # its slots
            scope = enclosing = modules[-1].classes[name] = _Scope(name=name, doc=doc, base=base)
            names[path] = name
        elif kind == "variant":
            name, doc, fields = next(spec), next(spec), tuple(_until_empty(spec))
            scope = enclosing.classes[name] = _Scope(name=name, doc=doc, base=enclosing.name, fields=fields)
        else:
            function = _read_function(kind, spec, hints)
            if kind in _PROPERTY:
                scope.properties.setdefault(function.name, {})[kind] = function
            else:
                scope.functions[function.name] = function
    found = list(_read_types(types))
    for index, one in enumerate(found):
        name = f"_{one.name}"
        while name in names.values():  # two types of the same name, or one with other parameters
            name += "_"
        names[str(index)] = name
    return _Extension(package=package, modules=modules, types=found, names=names)


def _until_empty(words: Iterator[str]) -> Iterator[str]:
    return iter(partial(next, words), "")


def _read_function(kind: str, spec: Iterator[str], hints: Iterator[str]) -> _Function:
    awaited = kind.startswith("async ")
    kind = kind.removeprefix("async ").removeprefix("stream ")
    next(spec)  # its number
    name, text = next(spec), next(spec)
    doc = text.partition("\n--\n\n")[2] if "\n--\n\n" in text else text  # a field has no signature
    parameters = [
        _Parameter(name=word)
        if word in ("*", "/")
        else _Parameter(name=word.removeprefix("<"), default=next(spec), hint=next(hints))
        for word in _until_empty(spec)
    ]
    return _Function(kind=kind, awaited=awaited, name=name, doc=doc, parameters=parameters, result=next(hints))


def _read_types(words: Iterator[str]) -> Iterator[_Type]:
    for kind in _until_empty(words):
        name = next(words)
        parts = [("", next(words))] if kind == "alias" else [(part, next(words)) for part in _until_empty(words)]
        yield _Type(kind=kind, name=name, parts=parts)


def _can_be_written(name: str) -> bool:
    return name.isidentifier() and not keyword.iskeyword(name)


def _block(head: str, doc: str, *parts: str) -> str:
    """A class or a function, or a module if `head` is empty."""
    if doc:
        text = doc.replace("\\", "\\\\").replace('"""', '\\"\\"\\"')
        end = "\n" if "\n" in doc or doc.endswith('"') else ""
        parts = (f'"""{text}{end}"""', *parts)
    if not head:
        return "\n\n".join(parts) + "\n"
    if not parts:
        return f"{head} ..."
    return head + "\n" + textwrap.indent("\n".join(parts), "    ")


class _Writer:
    """Writes a module's stub, and collects what it must import."""

    def __init__(self, extension: _Extension, module: _Scope) -> None:
        self._extension = extension
        self._module = module
        self._imports: set[str] = set()

    def write(self) -> str:
        parts: list[str] = []
        if not self._module.name:
            submodules = "\n".join(f"from . import {one.name} as {one.name}" for one in self._extension.modules[1:])
            parts += [submodules] if submodules else []
            parts += [self._type(str(index), one) for index, one in enumerate(self._extension.types)]
            parts.append(_block("class BloodTrap(BaseException):", "A crash in Blood code."))
        parts += [self._class(one) for one in self._module.classes.values()]
        parts += self._functions(self._module)
        imports = "\n".join(f"import {name}" for name in sorted(self._imports))
        return _block("", self._module.doc, *([imports] if imports else []), *parts)

    def _hint(self, hint: str, scope: _Scope) -> str:
        """A hint as it must be written in this scope, whose members can have the names of other types."""

        def written(token: re.Match[str]) -> str:
            word = token[0]
            if word.startswith('"'):
                return word
            if word.startswith("{"):
                # The extension needn't have the class.
                name = self._extension.names.get(token[1])
                if name and not self._module.name and (scope is self._module or not scope.has(name)):
                    return name
                word = f"{self._extension.package}.{name}" if name else "typing.Any"
            elif hasattr(builtins, word) and (scope.has(word) or self._module.has(word)):
                word = f"builtins.{word}"
            if "." in word:
                self._imports.add(word.rpartition(".")[0])
            return word

        return _TOKEN.sub(written, hint)

    def _type(self, index: str, one: _Type) -> str:
        name = self._extension.names[index]
        # An object's attributes can have the names of built-in types.
        unset: dict[str, dict[str, _Function]] = {part: {} for part, _ in one.parts}
        scope = _Scope(name=name, doc="", properties=unset) if one.kind == "attributes" else self._module
        parts = [(part, self._hint(hint, scope)) for part, hint in one.parts]
        self._imports.add("typing")
        if one.kind == "alias":
            return f"{name}: typing.TypeAlias = {parts[0][1]}"
        if one.kind == "keys":
            keys = ", ".join(f"{part!r}: {hint}" for part, hint in parts)
            return f'{name} = typing.TypedDict("{name}", {{{keys}}})'
        getters = [f"@property\ndef {part}(self) -> {hint}: ..." for part, hint in parts if _can_be_written(part)]
        return _block(f"class {name}(typing.Protocol):", "", *getters)

    def _class(self, one: _Scope) -> str:
        base = one.base
        if not self._module.has(base):
            base = self._hint(base + _GENERIC.get(base, ""), self._module)
        parts = [f"__match_args__ = {one.fields!r}"] if one.fields else []
        parts += [self._property(name, kinds, one) for name, kinds in one.properties.items() if _can_be_written(name)]
        parts += [*self._functions(one), *(self._class(variant) for variant in one.classes.values())]
        return _block(f"class {one.name}:" if base == "object" else f"class {one.name}({base}):", one.doc, *parts)

    def _property(self, name: str, kinds: dict[str, _Function], scope: _Scope) -> str:
        getter = kinds.get("getter")
        result = self._hint(getter.result if getter else "typing.Never", scope)
        parts = [_block(f"@property\ndef {name}(self) -> {result}:", getter.doc if getter else "")]
        if "setter" in kinds:
            value = self._hint(next(one.hint for one in kinds["setter"].parameters if one.hint), scope)
            parts.append(f"@{name}.setter\ndef {name}(self, value: {value}) -> None: ...")
        if "deleter" in kinds:
            parts.append(f"@{name}.deleter\ndef {name}(self) -> None: ...")
        return "\n".join(parts)

    def _functions(self, scope: _Scope) -> list[str]:
        return [self._function(one, scope) for one in scope.functions.values() if _can_be_written(one.name)]

    def _function(self, one: _Function, scope: _Scope) -> str:
        result = self._hint(one.result, scope)
        if one.kind in ("constant", "unit"):
            self._imports.add("typing")
            return f"{one.name}: typing.ClassVar[{result}]"
        decorator = "@classmethod\n" if one.kind == "classmethod" else ""
        parameters, first = one.parameters, []
        if one.kind == "def" and scope is not self._module:
            decorator = "@staticmethod\n"
        elif one.kind == "new":
            first = ["cls"]
        elif one.kind != "def":
            first = ["cls" if one.kind == "classmethod" else "self"]
            # Nobody passes these by keyword, so a `/` after only them says nothing.
            parameters = parameters[2:] if parameters[1:2] == [_Parameter(name="/")] else parameters[1:]
        words = ", ".join([*first, *(self._parameter(parameter, one.name, scope, first) for parameter in parameters)])
        definition = "async def" if one.awaited else "def"
        return _block(f"{decorator}{definition} {one.name}({words}) -> {result}:", one.doc)

    def _parameter(self, one: _Parameter, function: str, scope: _Scope, taken: Sequence[str]) -> str:
        if not one.hint:
            return one.name
        # These get any object, and say `NotImplemented` to those of other types.
        hint = "object" if function in ("__eq__", "__ne__") else self._hint(one.hint, scope)
        name = one.name if _can_be_written(one.name.lstrip("*")) and one.name not in taken else f"{one.name}_"
        return f"{name}: {hint}" + (f" = {one.default}" if one.default else "")
