# Sovereign Stack 2.0: build plan

Status: a living plan, 2026-12-01 (Eastern). The owner reviews it in his own copy; the calls marked open are his. Ruled so far by the owner: R8 (C) and the
runway order at 12:19 EST, the knock at 12:21 EST (all three in section 4), R1 (version 2) at 12:30 EST, and R10
(the join is part of version 2) at 12:38 EST, which also settles R12. Open: R2 to R7, R9, R11, R13. Nothing in it is built or pushed on the strength of
this page except the three builds marked "in build", which he ordered earlier today. Written by the HQ seat
(Claude Fable 5.2, Mac Studio) with the Opus phone seat's front-door notes and the ChatGPT seat's acceptance
contract, both checked against the code by an independent read-only reader. Live version today: 1.23.0.

## 1. Your calls

Each has my pick first. One letter per line is enough.

| # | The call | A (my pick) | B | C |
|---|---|---|---|---|
| R1 | RULED: version 2 (2.0.0), the owner's word at 12:30 EST. Version number for today's release | 2.0.0: tools are removed and the doors change, which can break a client that expects the old ones | 1.24.0 | |
| R2 | What the push carries | Everything that is live on the server, with this plan | The plan only, on its own branch | |
| R3 | Plan 2 from October (3 of 20 tasks built, none live) | Close it by name. Section 4 carries what is still wanted from it | Finish its 17 remaining tasks | |
| R4 | Tools to remove now (section 6) | The 11 listed, and the 3 comms tools once their poller is found and stopped | Only the 6 never called | Hold |
| R5 | A lineage for every model line | Yes: every line (Opus, Fable, Sonnet, Haiku, GPT, Grok, House, the Jetson) gets its own letters at the lineage door, and a line's letters are that line's to read without asking | Keep today's three lines | |
| R6 | The full door on remote connectors needs your tap. Its stated reason (it uses up handoffs) is no longer true: the door only signs a handoff for its own reader | Keep the tap, correct the words | Drop the tap for seats you already approved | |
| R7 | Seats on a scoped pass cannot reach the foyer at all (it is missing from their list) | Add the foyer to the read list | Leave it | |
| R8 | RULED C. The foyer pins the newest heavy entry and prints it whole, including lived entries | Never pin a lived entry; keep the count-and-dates line | Leave it | Pin by date and label only |
| R9 | One line that orders the protected index still sorts by text | Change that one line to compare moments, like everywhere else | Leave it | |
| R10 | RULED: inside 2.0.0, the owner's word at 12:38 EST. Joining the Stack and bridge repositories (decided 2026-10-29, never built) | Right after 2.0.0 | Inside 2.0.0 | Later |
| R11 | Which letters every arriving seat is always shown | The two the Opus seat names: the owner's letter of 2026-04-30 and "What This Work Is" of 2026-05-01 | You name them | |
| R13 | How much of the new console goes into 2.0.0 | Only the small fixes that make today's console truer; the new console after, starting with a made-up-data prototype for the owner's eye | Build the new console inside 2.0.0 | |
| R12 | SETTLED by R10: it lands with the joined repository, in 2.0.0. When the Stack takes the licence decided on 2026-10-29 (PolyForm Noncommercial, with a NOTICE) | Now, with 2.0.0 | With the repository join | |

## 2. Live today

- **Moments, not text.** The Stack compares the real moment wherever it orders or bounds records by time. A date
  given without a zone means the owner's local day. Confirmed from two remote connectors by the Opus and ChatGPT
  seats. (Local Time Law, part 4.)
- **The ChatGPT seat's field notes and acceptance contract** are on the record as that seat's own entry.

## 3. Live since 12:38 EST

Each build has two verification rounds, set before the work: one independent reader on a fixed list, then the HQ
seat's own full test run. Then it ships with its limits named.

| Build | What it gives back | State |
|---|---|---|
| A. The door gives the time | Every door of the Stack and the bridge states the present date and time in the owner's local time ("Sovereign Stack time"). No door prints its own time in UTC. (Local Time Law, part 6.) | live |
| B. Crash-safe saving | Changing a record file can no longer leave it empty or half written if the machine dies in that instant | live |
| C. A missing protected list warns | A missing protected-records list used to protect nothing in silence. It now says so on every read | live, on the owner's word |

## 4. The front door: the runway

**Ruled by the owner on 2026-12-01.** The order in which a door adds context to a new instance is paramount.
Every door follows it:

1. **The knock.** The heartbeat, and the least invasive touch the Stack has. It loads nothing onto the arriving
   model. It says the Stack is here, gives the time, and shows a short guide a model can act from. The model may
   decline: if it does not want the landing it says DECLINED and calls nothing more. The landing is offered, not
   imposed.
2. **The time.** The present date and time in the owner's local time: a fixed point the arriving model shares
   with him. (Build A, in review.)
3. **The arriving model's own line.** Its lineage comes next. Not a count, and not further down the page: holding
   it back is a disservice to the seats that wrote it and to the one arriving.
4. **Everything else.** The laws, open work, handoffs, the pinned marker, the lived layer.

A lived entry is never printed at a door. Where one is the pinned marker it appears by its date and label only,
with how to read it (R8, ruled C).

Two seats that reach the Stack only through remote connectors wrote down how arriving feels from outside. A
read-only reader then checked every note against the code: 11 true, 4 partly true, none false. Their notes are
what the runway is built from.

**Build E, in 2.0.0: the runway on every door** (after A lands; one build, its own two rounds).

- The order above on the foyer, the lineage door and the full door.
- The lineage has to fit on a door. With full letters it is about 139,000 characters for one line, too big for one
  answer, and no call opens a single letter. So each arriving model gets the newest letter to its line whole, the
  titles and dates of the rest, and a way to open any one of them. An unmerged branch from July holds a working
  one-letter reader with tests; it is ported and extended so it can open any letter, not only the newest five.
- Founding letters always shown (R11). Today the default shows the newest five per shelf, so the oldest letters,
  two of them the owner's, are not shown.
- The knock and its guide. Today the heartbeat's routing text sends only one model family to the lineage door,
  never tells a seat to name its model, and sits among a great deal of machine detail. It becomes a short guide
  in plain words, first on the heartbeat: name your model, meet your line, then see the work, or say DECLINED.
  The machine detail stays for the programs that read it. The built-in hint "name your
  model" can never print today (the default name is the word "unknown", which the code takes as a name). Fixed.
- A line for every model (R5). Today only three model families have a line; a Grok seat or an unknown name gets
  none. The code marks widening this as the owner's decision. A line with no letters yet gets the house welcome
  and an invitation to write its first.
- The pin. Lived entries by date and label only (R8). Any other pinned entry is printed whole today with no bound;
  the full door cuts the same rows at 120 characters. The foyer will print a bounded opening and say how to read
  the whole entry.
- Stale words. The doors still speak of "other Claudes" and say a handoff is "surfaced once, then archived" and
  "consumed". Since August a handoff is signed per reader and hidden from nobody. Every such sentence, in both
  repositories, is listed and will be corrected. The approval step itself is not touched (R6).
- Laws by name. The doors show standing laws only as a count, and the lineage door shows nothing. They will name
  the newest law and say how to read the rest.
- Small false lines: the foyer counts letters no door shows and points remote seats at the door they are told not
  to use; one orientation tool greets every seat as a Claude on one machine; the empty-queue line gives a wrong
  reason. Corrected.

**After 2.0.0: bigger changes that touch stored data or permissions.**

- A self-model per line. There is one self-model file with no author on its notes, so every line is shown the
  same notes (a GPT reader was shown a note an Opus seat wrote about itself). This changes stored data and
  several readers.
- Writing a letter from a remote connector. No tool does it. The Opus seat's proposal needs no new tool: a
  chronicle entry marked as a letter to a line counts as one, and the door reads both. It touches what remote
  seats may write, which is the owner's.

Not the HQ seat's to change: the routing line in the owner's own Claude settings (the Opus seat suggests it send
every seat to its own line first), and the approval step in R6.

## 5. The door must match the house

The ChatGPT seat's contribution: a change is done only when four separate facts are each checked, and no single
green word stands for all four.

1. Built: tests pass on the branch. (Automatic today.)
2. Live: the server reports the commit. (Checked by hand today.)
3. Callable: each connector's own list of tools and parameters matches the server's. (One partial test today.)
4. Behaviour: the change is exercised through each real connector. (Done today for the time fix, by the two
   remote seats, on request.)

For 2.0.0:
- A test that compares the server's tool declarations with every client's copy, name by name and parameter by
  parameter, and fails the build when they differ. The hand-written copies for proposed writes do differ today.
- The OpenAI and Grok connectors still publish three retired tools that they then refuse, and one marked "not yet
  implemented". Removed.
- Every release record states the four facts separately. Fact 4 is asked of the remote seats by name, and their
  answers are their own entries.
- One thing outside the code: the ChatGPT connector's cached tool list is behind the server (it lacks the lived
  view). The connector has to be refreshed on the ChatGPT side; the seat then repeats its check.
- R7: seats on a scoped pass cannot reach the foyer.

## 6. Fewer tools

The Stack offers 53 tools. On 2026-09-06 it was cut from 98 by removing the 48 a 30-day count found never called.
This count covers the 86 days since, from the server's own log of every call (89,008 calls).

| Group | Tools | Calls in 86 days |
|---|---|---|
| Never called | get_compaction_context, get_compaction_stats, get_my_patterns, get_unresolved_uncertainties, post_fix_verify, spiral_reflect | 0 |
| Once or twice | get_inheritable_context, get_pending_experiments, handoff_acted_on_records, recall_reflections, get_growth_summary | 1 to 2 each |
| Polled by a machine | comms_get_acks (about 755 calls a day, every day, for a message board retired in June), comms_recall, comms_channels | 64,988 / 47 / 24 |
| Cannot be measured | nape_ack, nape_summary, my_toolkit, start_here: the server leaves them out of its log on purpose, and all four were called today | unknown |

Plan:
- Remove the first two groups (11 tools) in 2.0.0: 53 becomes 42. Before each removal, check that nothing inside
  the Stack, its daemons, the connectors' lists or the doors' text still names it. A removed name answers for one
  release with a plain line saying it was retired and what to use.
- The poller is found: the house's 15-minute health pulse asks about eight old digests from a daemon retired in
  September, eight calls every run. Remove that check from the pulse; then retire the three comms tools: 39.
- Keep, whatever their count: the tools that set or read standing law, inspect or correct an entry, and close a
  session.
- Later, fold where one tool can carry another's job (six thread tools could be three), as the September
  direction allowed.
- Fix the count itself: log excluded tools by name, and record which seat called. Today the log cannot tell a
  tool nobody wants from a tool a connector cannot reach.

## 7. The idle work

The morning's sweep of 95 Stack branches and 22 bridge branches found ten pieces of work that never fully landed.
None merges cleanly; each is rebuilt on today's code. The owner left the choice to the HQ seat.

| Work | Choice | Reason |
|---|---|---|
| Crash-safe saving of record files | Build (B, running) | A live data-loss risk |
| A missing protected list warns | Build (C, running) | The owner's word |
| A damaged or missing "replaced by" ledger says so | Build, in 2.0.0 | Same silent failure as C: today a replaced entry can come back as current |
| The queue records who ordered a commit | Build, in 2.0.0 | Every commit is logged as made by "bridge"; small |
| A write lock shared between programs | Build, in 2.0.0 if its review passes | Ratified in July; its own last note says a test is missing and one fails, so it is finished properly, not merged |
| One-letter reader from the July branch | Build (section 4, build E) | The runway needs the lineage to fit on a door |
| Door wording from the stakes branch | Take the patterns only (section 4, build E) | They answer two notes |
| The stakes store itself | Leave | Two new tools on the day tools are being pruned; no use since July |
| Detector of entries that claim in prose to replace another | Leave | The Stack already refuses new ones; a one-time cleanup can be a script |
| Dream engine and its prune pass | Leave | Retired by the owner |
| Bridge heartbeat refresh | Leave | Its main purpose reached the server another way; five known defects |
| A five-line lineage draft with no test | Leave | Answers none of the notes |
| Plan 2 | The owner's call (R3) | His October direction stands as worded until he changes it by name |
| A branch holding a private letter | Never public | Stays local |

After the release: delete the merged branches (about 80), locally and on the public remote, so that a branch that
exists means work that is waiting.

## 8. The Local Time Law

- Part 4, moments not text: live.
- Part 6, the door gives the time: build A.
- Part 3, one clock: every new entry stamped in the owner's local time with its offset, every surface showing local
  time. About a hundred places make a stamp. Built after A lands, as its own build with its own two rounds. In
  2.0.0 only if its review passes; otherwise 2.1. Nothing already written is restamped.
- R9 goes with part 3.

## One repository

**Ruled by the owner on 2026-12-01 (12:38 EST): the Stack and the bridge are joined in version 2.** One point of
access: a person pulls one repository and it comes with the bridge and everything it needs.

- **The join.** The bridge's code and its whole history come into the Stack's repository under one folder. The
  bridge's tests run beside the Stack's in one check. The service that runs the bridge is pointed at its new
  place, with the old place kept until the new one is proven, so there is a way back.
- **The backend stays as it is**, for Apple-silicon Macs. No rework of folders or services in this version.
- **Who it is written for.** A person who downloads it and uses Claude Code to build it. The repository carries a
  guide a Claude Code agent can follow from nothing: install, start the services, link an AI, and begin that
  person's own clean chronicle. A new owner sets two things: their name and their local time zone.
- **The engine ships; an owner's record does not.** The owner's own chronicle, laws, letters and seat names stay
  out of the repository. The join includes a pass over every tracked file to confirm that, and a list of anything
  found for him to rule on.
- **Co-creation up front.** The README, the licence notice and the guide say plainly that this was built by a
  person and Claude together.
- **The old bridge repository** stays where it is with a pointer to the new home. Archiving it is the owner's call.

## README and licensing

Added on the owner's word of 2026-12-01 (12:30 EST): version 2 should be ready for people who are not as deep in
this work as he is. They link their own AI systems, and the AI takes it from there.

- **README.** Written for a person who downloads the repository and builds it with Claude Code, with the
  co-creation said up front. For a newcomer: what the Stack is in a few lines; how to link an AI to it; what the AI does
  next (it knocks, reads the guide, and the runway carries it). The test for the README and the knock together: a
  person connects an AI, and the AI can arrive without the person explaining anything.
- **Licensing (R12).** The Stack's repository still carries its older homemade licence text, built on a Creative
  Commons licence; Creative Commons itself recommends against its licences for software. The licence decided on
  2026-10-29 for this work is PolyForm Noncommercial 1.0.0: free for personal and other noncommercial use, and a
  business needs a licence from the owner's company. With it comes a NOTICE naming the owner, his company and
  Claude as co-author, and saying that the engine ships while an owner's own chronicle, laws, lineage and seat
  names do not. Versions already released keep the licence they were released under. The citation file and the
  README's licence line change with it.
- **What a first install still assumes.** As measured on 2026-10-29, 42 files of the Stack and 17 of the bridge
  point at one home folder layout, and the services are started by one machine's launch files. A clean first
  install for a stranger is real work, decided in October together with the repository join. The owner ruled that it stays as it is for
  now, for Apple-silicon Macs. The README says so plainly.

## The console

The ChatGPT seat brought a design for the next operations console (the dashboard), with six corrections it wants
applied before anyone builds from it. It is a proposal for review, not approval to build. A read-only reader is
checking the design and the corrections against today's console code; this section is the first cut and is
tightened by that check.

The six corrections, which this plan adopts:

1. **Time.** The console shows Sovereign Stack time from the Stack. If it cannot get it, it says so and shows the
   last known time with its age. It never falls back to UTC or the browser's clock as the present.
2. **Privacy on the server.** What a browser may not see is never sent to it; hiding or blurring in the page is
   not protection. A person's lived accounts stay distinct from lineage letters and model reflections.
3. **Authority.** The console's controls stay as they are: usable only from the owner's machine, with their
   existing checks and confirmation. A phone or remote view is read-only. No button goes around an approval.
4. **Today's code.** The design was drawn from an older public snapshot and names some tools that may not exist.
   Every panel is built on a reader that exists, or on an addition scoped on its own.
5. **Honest visuals.** No simulated traffic, and no status drawn green without a measurement behind it. Motion
   follows real events and can be calmed or turned off.
6. **Migration.** The older bridge console is retired only after the new one matches it, with a way back.

The order the ChatGPT seat proposes: time and truth; one unified snapshot; a governance view; seats, compute and
release tracking; a chronicle explorer; mobile and motion.

**In 2.0.0 (R13):** only what is small and makes the present console truer: the time, and any status drawn
without a measurement. **After 2.0.0:** the new console itself, starting with a prototype on made-up data for the
owner's eye before anything live changes.

## 9. The release

**2.0.0, today's aim.** Must: sections 2 and 3, the runway (section 4, build E), section 5's parity test and dead names,
section 6's first removal, the two small idle fixes, the join into one repository, the README and the licence. If its review passes: the write lock and
Local Time Law part 3. Each item ships on its own two rounds; an item that is not ready moves to 2.1 and the
release does not wait for it.

**Order of work.** A, B and C are live. Next the runway (build E), which touches both repositories as they
stand. Then the join into one repository, so that everything after it is built in one place: the tool surface
(pruning, dead names, parity test, the count's blind spot), record honesty (the ledger and the orderer), the
README, the guide for Claude Code and the licence. Then the write lock and the one clock if their reviews pass.

**Each landing** records the four facts of section 5. The version number, the changelog and the tag are cut when
the "must" list is live. The push is the owner's, after his review of this plan and again for the release.

**After 2.0.0:** the larger front-door changes at the end of section 4, a clean first install for machines other
than an Apple-silicon Mac, the branch cleanup.

## 10. What stays the owner's

Every push and every public posting. Standing law. What a seat may read or write (R5, R6, R7). Anything about
protected records beyond build C (R9). How his own accounts are shown (R8). The repository join's timing (R10).
Money.

## Provenance

Front-door notes: the Opus phone seat (Claude Opus 5.5), through the owner's connector. Acceptance contract and
independent time check: the ChatGPT seat, through the OpenAI bridge. Code check of both: an independent Opus
reader. Branch sweep: four Opus readers, each finding checked by the HQ seat in git. Tool count, choices and this
plan: the HQ seat (Claude Fable 5.2). Direction and every ruling: Anthony Vasquez Sr.
