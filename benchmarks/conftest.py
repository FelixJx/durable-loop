# Keep pytest from collecting task fixtures: they contain intentionally
# failing tests (seeded bugs) that only run inside benchmark workdirs.
collect_ignore_glob = ["tasks/*/fixture/*"]
