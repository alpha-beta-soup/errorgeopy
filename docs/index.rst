errorgeopy
==========

*Python geocoding in a disagreeing world.*

errorgeopy wraps `geopy <https://geopy.readthedocs.io/>`_ to run one geocoding
query against many providers at once, and treats the set of answers as a
single, uncertain, spatial result: a multipoint, its hulls, minimum bounding
circle and covariance ellipse, its clusters, a radius of disagreement in
metres, and unitless measures of agreement and contradiction. Each answer
keeps its provider, rank, claimed precision and confidence, bounding box and
address components. The README on
`GitHub <https://github.com/alpha-beta-soup/errorgeopy>`_ walks through it.

Quick start
-----------

.. code-block:: python

   from errorgeopy import GeocoderPool, Precision

   pool = GeocoderPool()  # free, no-sign-up providers
   result = pool.geocode("High Street, Lower Hutt, New Zealand")

   result.multipoint       # every provider's answer, WGS84
   result.mbc_radius       # how far apart they are, in metres
   result.agreement(500)   # share of answers within 500 m of the medoid
   result.contradiction()  # share of pairs further apart than claimed
   result.at_least(Precision.STREET).first_choices().mbc_radius  # precise answers, one per provider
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
