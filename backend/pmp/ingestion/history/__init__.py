"""Direct history retrieval from a plant's historian, or from whatever keeps its history.

Every kind of system sits behind one contract (contract.HistorySource), so the import does
not depend on which one a site has:

    pi_web_api   AVEVA PI, through PI Web API
    iotdb        Apache IoTDB 1.x, through its REST service
    sql          any database with a history table and an installed SQLAlchemy driver
    <plug-in>    a package with an entry point in the group `pmp.history_sources`

A site with none of these uploads a CSV or Parquet export (pmp.ingestion.backfill), or
builds up its history from the live feed.
"""
