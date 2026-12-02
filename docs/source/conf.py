import os
import sys

from docutils import nodes

sys.path.insert(0, os.path.abspath("_ext"))

project = "mango-energy-environments"
author = "Digitalized Energy Systems, University of Oldenburg"
copyright = "2024, Rico Schrage, Digitalized Energy Systems, University of Oldenburg"

extensions = [
    "myst_parser",
    "sphinx.ext.autodoc",
    "sphinx.ext.autosummary",
    "sphinx.ext.napoleon",
    "sphinx.ext.intersphinx",
    "sphinx.ext.viewcode",
    "sphinx_copybutton",
    "sphinx_design",
    "sphinxcontrib.mermaid",
    "envcard",
]

exclude_patterns = []
myst_enable_extensions = ["colon_fence", "deflist"]
myst_heading_anchors = 3

mermaid_fullscreen = False
mermaid_height = "auto"

autodoc_member_order = "bysource"
autodoc_typehints = "signature"
autodoc_typehints_format = "short"
autodoc_default_options = {"members": True}
autosummary_generate = False
napoleon_google_docstring = False
napoleon_numpy_docstring = True
python_maximum_signature_line_length = 88
toc_object_entries_show_parents = "hide"
# type hints resolve to private modules that the libraries' inventories don't list
nitpick_ignore_regex = [
    ("py:class", r"pandas\.core\..*"),
    ("py:class", r"pandapower\.auxiliary\.pandapowerNet"),
]

intersphinx_mapping = {
    "python": ("https://docs.python.org/3", None),
    "numpy": ("https://numpy.org/doc/stable/", None),
    "pandas": ("https://pandas.pydata.org/pandas-docs/stable/", None),
    "networkx": ("https://networkx.org/documentation/stable/", None),
    "mango": ("https://mango-agents.readthedocs.io/en/latest/", None),
    "monee": ("https://monee.readthedocs.io/en/latest/", None),
    "pandapower": ("https://pandapower.readthedocs.io/en/latest/", None),
}

html_theme = "furo"
html_title = "mango-energy-environments"
html_static_path = ["_static"]
html_css_files = ["custom.css"]
html_theme_options = {
    "source_repository": "https://github.com/Digitalized-Energy-Systems/mango-energy-environments/",
    "source_branch": "main",
    "source_directory": "docs/source/",
    "top_of_page_buttons": ["view", "edit"],
    "light_css_variables": {
        "color-brand-primary": "#c2410c",
        "color-brand-content": "#c2410c",
        "color-brand-visited": "#9a3412",
    },
    "dark_css_variables": {
        "color-brand-primary": "#fb923c",
        "color-brand-content": "#fb923c",
        "color-brand-visited": "#fdba74",
    },
}


def _strip_trailing_blank_lines(app, doctree):
    # literalinclude with :end-before: keeps the blank lines before the next definition
    for block in doctree.findall(nodes.literal_block):
        if (
            block.rawsource == block.astext()
            and block.rawsource != block.rawsource.rstrip()
        ):
            block.rawsource = block.rawsource.rstrip()
            block[:] = [nodes.Text(block.rawsource)]


def _readable_factory_defaults(
    app, what, name, obj, options, signature, return_annotation
):
    # dataclass default_factory shows as <factory>, which Sphinx cannot parse as a signature
    if signature and "<factory>" in signature:
        return signature.replace("<factory>", "..."), return_annotation
    return None


def setup(app):
    app.connect("doctree-read", _strip_trailing_blank_lines)
    app.connect("autodoc-process-signature", _readable_factory_defaults)
