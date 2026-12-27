-- The tags of the tracks of streaming-history.zip, for `make e2e-enrich` once the history is imported.
-- One statement per artist, matched on the end of the fingerprint (`title|artist`).

UPDATE museflow_track
SET genres = '{indie-rock,alternative-rock}', moods = '{melancholic}', locales = '{en}'
WHERE fingerprint LIKE '%|the velvet lanterns';

UPDATE museflow_track
SET genres = '{neo-soul,r-n-b}', moods = '{romantic,chill}', locales = '{en}'
WHERE fingerprint LIKE '%|mira solenne';

UPDATE museflow_track
SET genres = '{ambient-electronic,electronic}', moods = '{peaceful,focus}', locales = '{}'
WHERE fingerprint LIKE '%|kodo driftwood';

UPDATE museflow_track
SET genres = '{indie-pop}', moods = '{introspective}', locales = '{fr}'
WHERE fingerprint LIKE '%|les marees hautes';
