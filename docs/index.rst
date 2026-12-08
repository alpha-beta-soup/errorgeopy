errorgeopy
==========

*Python geocoding in a disagreeing world.*

errorgeopy wraps `geopy <https://geopy.readthedocs.io/>`_ to run one geocoding
query against many providers at once, and treats the set of answers as a
single, uncertain, spatial result: a multipoint, its hulls and minimum bounding
circle, its clusters, and a radius of disagreement in metres.

Quick start
-----------

.. code-block:: python

   from errorgeopy import GeocoderPool

   pool = GeocoderPool()  # free, no-sign-up providers
   location = pool.geocode("High Street, Lower Hutt, New Zealand")

   location.multipoint       # every provider's answer, WGS84
   location.mbc_radius       # how far apart they are, in metres
   location.convex_hull      # polygon of disagreement
   for cluster in location.clusters:
       print(cluster.label, len(cluster.location), cluster.centroid)

Contents
--------

.. toctree::
   :maxdepth: 3

   errorgeopy

Indices and tables
------------------

* :ref:`genindex`
* :ref:`modindex`
* :ref:`search`
