import importlib.resources


def test_the_package_tells_type_checkers_it_is_typed() -> None:
    assert importlib.resources.files("brongersmai").joinpath("py.typed").is_file()
