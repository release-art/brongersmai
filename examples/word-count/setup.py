from setuptools import setup

from brongersmai import BloodExtension, build_ext

setup(
    ext_modules=[BloodExtension("word_count", package="word_count", service="word_count.Text")],
    cmdclass={"build_ext": build_ext},
)
