# Configuration file for the Sphinx documentation builder.
# https://www.sphinx-doc.org/en/master/usage/configuration.html

import errorgeopy

project = "errorgeopy"
copyright = "2016-2026, Richard Law"
author = "Richard Law"
version = errorgeopy.__version__
release = errorgeopy.__version__

extensions = [
    "sphinx.ext.autodoc",
    "sphinx.ext.napoleon",
    "sphinx.ext.todo",
    "sphinx.ext.viewcode",
    "sphinx.ext.intersphinx",
]

# Render "Attributes:" sections as fields of the class, so that dataclass
# and NamedTuple fields, which autodoc also documents, are not described
# twice.
napoleon_use_ivar = True

intersphinx_mapping = {
    "python": ("https://docs.python.org/3", None),
    "geopy": ("https://geopy.readthedocs.io/en/stable/", None),
    "shapely": ("https://shapely.readthedocs.io/en/stable/", None),
}

autodoc_member_order = "bysource"
todo_include_todos = True

templates_path = ["_templates"]
exclude_patterns = ["_build", "Thumbs.db", ".DS_Store"]
source_suffix = ".rst"
master_doc = "index"
language = "en"
pygments_style = "sphinx"

html_theme = "furo"
html_static_path = []
