from setuptools import find_namespace_packages, setup


setup(
    name="cli-anything-blender-personal",
    version="0.7.1",
    description="Stateful CLI companion for the Blender Personal MCP plugin",
    packages=find_namespace_packages(include=["cli_anything.*"]),
    python_requires=">=3.11",
    install_requires=["click>=8.1"],
    package_data={"cli_anything.blender_personal": ["README.md", "skills/*.md", "tests/TEST.md"]},
    entry_points={"console_scripts": ["cli-anything-blender-personal=cli_anything.blender_personal.blender_personal_cli:main"]},
)
