"""Local Python notebooks (LA-13).

A notebook is a Jupyter notebook v4 file whose cells run in a kernel: a second
local process started from the same executable. The application keeps the
database connection; the kernel gets data only through the bridge object
``dbv``.

Modules
    ``wire``      typed values as JSON, shared by both processes
    ``document``  the notebook model and its ``.ipynb`` form
    ``kernel``    the kernel process: runs cells, captures output, ``dbv``
    ``client``    the application's end of the kernel channel

``wire`` and ``kernel`` import only the standard library, so a kernel starts
quickly and carries none of the application.
"""
