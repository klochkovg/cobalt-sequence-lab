# Summarize a `cobalt stats` CSV: record count and mean length / GC fraction.
# Base R only: paths and params come from the COBALT_* environment variables.
stats <- read.csv(Sys.getenv("COBALT_INPUT_STATS"))
min_length <- as.numeric(Sys.getenv("COBALT_PARAM_MIN_LENGTH", "0"))
kept <- stats[stats$length >= min_length, ]

summary <- data.frame(
  records = nrow(kept),
  mean_length = if (nrow(kept) > 0) mean(kept$length) else NA,
  mean_gc_fraction = if (nrow(kept) > 0) mean(kept$gc_fraction) else NA
)
write.csv(summary, Sys.getenv("COBALT_OUTPUT_SUMMARY"), row.names = FALSE)
cat("summarized", nrow(kept), "of", nrow(stats), "records\n")
