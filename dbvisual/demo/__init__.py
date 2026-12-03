"""The sample database and its ready-to-use examples (LA-11, LA-14).

``build``     writes ``DBVisual_Demo.sqlite`` from fixed inputs (run by a
              developer; the result is shipped in ``assets``)
``examples``  the sheets, reports, analyses and the notebook of each example
``install``   copies the shipped database into the user's data folder on first
              use and registers the connection and the examples

Four datasets are synthetic and labelled so in the database. The room-treatment
case is the numerical content of a supplied workbook, checked against
``dbvisual/demo/assets/reverberation-room.json``.
"""
