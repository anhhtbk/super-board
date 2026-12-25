# On GitLab, a card's column is its label, and the latest label wins

GitLab CE has no project field like the Status field super-board uses on GitHub, so a card's column is one `status::*` label on the issue. The free tier does not make scoped labels exclusive, so two agents moving a card at once can leave it with two column labels. When that happens, the label added last wins, ordered by label event ID. The GitLab issue board is only a view for people; super-board never reads it to learn a column.

## Considered Options

- **Rely on scoped labels to keep one column per card.** Rejected: exclusivity is a paid feature, and on the free tier `status::qa` is an ordinary label.
- **Stop on two column labels.** Rejected: concurrent moves left two labels in 19 of 20 trials, so runs would stop for a harmless race.

## Consequences

- A move adds the new label and removes the others in one request, reads the issue back, and removes any extra column label. Reads work out the right column but never write.
- A closed issue with any column label is Done, whatever that label says.
- Label names are fixed. Only `board setup` creates them, because GitLab silently creates a mistyped label.
- People can edit or delete the issue board without affecting a run.
