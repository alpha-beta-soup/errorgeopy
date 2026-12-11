API reference
=============

Everything listed under ``__all__`` in the package can be imported from
``errorgeopy`` itself (``from errorgeopy import GeocoderPool, Precision``).
The modules below are where each is defined.

errorgeopy.geocoders
--------------------

.. automodule:: errorgeopy.geocoders
    :members:
    :undoc-members:
    :show-inheritance:

errorgeopy.candidate
--------------------

.. automodule:: errorgeopy.candidate
    :members:
    :undoc-members:
    :show-inheritance:

errorgeopy.geocode
------------------

.. automodule:: errorgeopy.geocode
    :members:
    :undoc-members:
    :show-inheritance:

errorgeopy.reverse
------------------

.. automodule:: errorgeopy.reverse
    :members:
    :undoc-members:
    :show-inheritance:

errorgeopy.batch
----------------

.. automodule:: errorgeopy.batch
    :members:
    :undoc-members:
    :show-inheritance:

errorgeopy.precision
--------------------

.. automodule:: errorgeopy.precision
    :members:
    :undoc-members:
    :show-inheritance:

errorgeopy.confidence
---------------------

.. automodule:: errorgeopy.confidence
    :members:
    :undoc-members:
    :show-inheritance:

errorgeopy.bbox
---------------

.. automodule:: errorgeopy.bbox
    :members:
    :undoc-members:
    :show-inheritance:

errorgeopy.components
---------------------

.. automodule:: errorgeopy.components
    :members:
    :undoc-members:
    :show-inheritance:

errorgeopy.iso
--------------

.. automodule:: errorgeopy.iso
    :members:
    :undoc-members:
    :show-inheritance:

errorgeopy.cache
----------------

.. automodule:: errorgeopy.cache
    :members:
    :undoc-members:
    :show-inheritance:

errorgeopy.explore
------------------

.. automodule:: errorgeopy.explore
    :members: explore, COLOURS, NOISE_COLOUR, TILES, MAX_SHAPE_RADIUS

errorgeopy.cli
--------------

.. automodule:: errorgeopy.cli
    :members: main, FORMATS

errorgeopy.Ellipse
------------------

Defined in a private module and imported from ``errorgeopy``; returned by
:meth:`~errorgeopy.CandidateCollection.ellipse_axes`.

.. autoclass:: errorgeopy.Ellipse
    :members: semi_major, semi_minor, bearing
