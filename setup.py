"""Include the shared PHP interface as package resources in wheels."""
from pathlib import Path
from shutil import copy2
from setuptools import setup
from setuptools.command.build_py import build_py


class BuildWithUI(build_py):
    def run(self):
        super().run()
        source = Path(__file__).parent / "web"
        target = Path(self.build_lib) / "webcopy/ui"
        for relative in ("index.php", "assets/app.js", "assets/style.css"):
            destination = target / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            copy2(source / relative, destination)


setup(cmdclass={"build_py": BuildWithUI})
