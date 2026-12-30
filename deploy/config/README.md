Configuration files the web and worker containers read at `/config`, read-only. For example
`history.toml`, the connections for history retrieval (docs/gateway-icd.md §4.1). Do not put
passwords here: name an environment variable of `deploy/.env` instead.
