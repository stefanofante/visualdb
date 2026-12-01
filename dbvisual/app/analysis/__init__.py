"""Live analysis of sheet and report data: charts, statistics and derived fields.

The package is layered so that everything numerical can be tested without a UI:

* ``model``     - the saved, versioned description of an analysis;
* ``fields``    - calculated columns (dependencies, missing values, errors);
* ``dataset``   - one filtered, ordered, scoped result shared by every consumer;
* ``stats``, ``trend``, ``uncertainty`` - the numerical methods;
* ``charts``    - the chart drawn from a result (ECharts options);
* ``session``   - the live link between an editor and its analysis views.
"""
