# C of ADR-0025's #301 amendment: the scored rows that were lost and whose scored run
# has a heal that a claim's spelling ended. bench/README.md, *Benchmark run*, has the
# command, which reads both apps' report.json.

if all(.[]; .split == "dev") then . else error("a report of another split than dev") end
| if all(.[].runs[] | .heals_claim_dropped, .heals_claim_refused; type == "number")
  then . else error("a receipt without its counts") end
| {
    apps: map(.app),
    commits: (map(.commit) | unique),
    rows: [
      .[] | . as $report
      | .pairs[]
      | select((.score.kind == "bug" and (.score.exact_match | not))
            or (.score.kind == "benign" and (.score.healed | not)))
      # The last run is the scored one.
      | .runs[-1] as $scored
      | $report.runs[]
      | select(.number == $scored and .heals_claim_dropped + .heals_claim_refused > 0)
      | {app: $report.app, case, spec, run: .number, outcome, heals_claim_dropped, heals_claim_refused}
    ],
    # Every run's, clean runs and repeats included.
    heals: {
      dropped: (map(.runs[].heals_claim_dropped) | add),
      refused: (map(.runs[].heals_claim_refused) | add)
    }
  }
| {C: (.rows | length)} + .
