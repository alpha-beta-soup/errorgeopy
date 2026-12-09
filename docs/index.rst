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

   from errorgeopy import GeocoderPool, Precision

   pool = GeocoderPool()  # free, no-sign-up providers
   result = pool.geocode("High Street, Lower Hutt, New Zealand")

   result.multipoint       # every provider's answer, WGS84
   result.mbc_radius       # how far apart they are, in metres
   result.agreement(500)   # share of answers within 500 m of the medoid
   result.at_least(Precision.STREET).mbc_radius  # ... ignoring vague answers
   result.convex_hull      # polygon of disagreement
   for cluster in result.clusters():
       print(cluster.label, cluster.providers, cluster.medoid)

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
