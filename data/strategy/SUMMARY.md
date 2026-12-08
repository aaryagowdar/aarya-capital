# Weekly review - 2026-12-05

**This week:** book -1.47% vs SPY -0.66% (excess -0.81%).  
**Laptop era:** book -1.47% vs SPY -0.66% (excess -0.81%).

**New playbook v1 is live from the next session** (written by claude-code:opus).

## How the week went

The firm lagged SPY this week: the book fell 1.47% while SPY fell 0.66%, an excess of -0.81%. Most of the gap did not come from new mistakes. It came from paying for old ones. CEG (-13.4%), TSM (-11.9%) and JPM (-7.1%) had been sitting below their own invalidation floors since 09-22 and early November, and the 11-30 sessions finally sold them. The firm also held MSFT through a 15% twenty-day slide before its $460 floor fired on 12-04. It exited at +10.24%, so the gain was kept but most of the peak was not. Four theses closed, one of them a winner, for a 25% win rate on a sample too small to mean much. Average loss (-10.8%) was about as large as average win (+10.2%), and the cause is that losers were held far past their floors.

The week's process changes were the right ones. A fired floor now gets a sale or a written, checkable reason at that session's close. Idle cash fell from about 37% to about the 3% buffer through SGOV. Buys now need a quant row. The 12-03 and 12-04 sessions were the cleanest the firm has run. The book's remaining weaknesses are structural:
- The tactical sleeve (GILD plus XLE, about 32.5%) is above its 25% ceiling.
- Core is SPY alone.
- Dividend is JNJ alone, at 12.9% against a 20% target.
- Speculative is empty against a 10% target.
- Healthcare (GILD plus JNJ, about 30%) is the largest theme.

No agent has a graded call yet (radar 40 pending, analysts 21, regime 4), and every sleeve is insufficient_data. So this first playbook keeps the owner's split and the radar weights unchanged. It codifies the discipline that started working this week and directs new money toward filling the empty and thin sleeves in a diversified way.

One data problem: the BOOK NOW snapshot still shows MSFT at 14.69% and JNJ at 4.99%. That contradicts the 12-04 fills (33 MSFT sold, which matches a roughly 15% position) and the allocation block. The snapshot looks stale, from before 12-04. The desk must confirm at Monday's open that MSFT is fully out. If any MSFT shares remain, treat them as an orphan position with no thesis and sell them at that session.

## What worked

- Selling at the floor locked in the gain: MSFT was exited at +10.24% the day its $460 floor fired. A winner was not left to turn into a loss the way CEG and TSM did.
- Idle cash went from about 37% (11-30) to about the 3% buffer (12-04 close) through SGOV, as the 12-03 lesson requires. Safe now earns T-bill yield instead of sitting as cash.
- The GILD trims (12-01 at +29.1%, 12-03 at +26.8%) took profit on the book's best name while keeping most of the position, and moved the largest weight from about 27% toward 17%.
- Discipline about quant rows held. The 12-02 close refused to buy names without rows, and Risk downsized JNJ and FIVE, keeping weak conviction-5 ideas small.
- The 11-30 sessions owned the stale-floor failure in plain language, which is what charter rule 6 asks for.

## What failed

- Fired floors were ignored for weeks to months: JPM from 09-22, TSM from 11-04, CEG from 11-05. Together that cost about -32 points of position-level losses, and it is the main reason the firm's average loss is so large.
- MSFT was held from a near-peak through a 15% twenty-day drawdown. The floor sat too far below the price to protect the gain, and the firm captured +10% of a move that had been +26% in August.
- JNJ was bought on 12-01 after an FDA approval headline and fell 2.4% the same day, then cut full-year EPS guidance on 12-02. The 12-04 add took it to about 13% anyway. It was argued as a sleeve fill, but it doubles down on a healthcare theme that is already about 30% of the book.
- The sleeves are lopsided. Tactical is about 32.5% against a 25% ceiling. Core is one ticker (SPY). Dividend is one ticker (JNJ). Speculative is empty. That is the opposite of the diversification the charter asks for.
- The 11-30 open session proposed trades that show fills '@ None', and the close session re-proposed them. Combined with the stale BOOK NOW snapshot, the firm cannot fully trust its own position data yet.

## Decisions taken, and why

- **Fired-floor rule. At each close every position is checked against its floor. A fired floor is sold at that close unless the memo writes a checkable reason to hold and a review date no more than 5 sessions out. Floors are raised to entry once a position is up 20%.**  
  Why: CEG, TSM and JPM were held weeks to months below their floors and closed at -13.4%, -11.9% and -7.1%. MSFT gave back most of a +26% gain before its distant floor fired.
- **Fund the under-target sleeves from SGOV. Buy dividend and core names (not only SPY) at 4-8% per session, and diversify core with at most one non-SPY holding. Idle cash stays at or below the 3% buffer at every close.**  
  Why: Safe is at about 23% against a 15% target. Dividend (12.9% vs 20%) and core (24.3% vs 40%) are under target, and each is a single ticker. The 12-04 lesson warns against filling core with SPY alone.
- **Open the speculative sleeve under strict entry rules: at most two positions of 2-4% each, radar score of at least 0.55 with sentiment and analyst among the drivers, sentiment of +0.2 or higher, two independent catalyst reports, and a -15% stop.**  
  Why: Speculative is at 0% against a 10% target, so the aggressive-growth mandate is unfilled. The radar has 40 pending calls and no graded record yet, so the sleeve starts small and tests the radar with little money at risk.
- **Freeze new tactical buys while tactical is above its 25% ceiling, and cap any one theme at 35% of the book. Bring tactical back into band through GILD trims on strength and XLE exits on floor or thesis, not through retagging.**  
  Why: Tactical is about 32.5% (GILD plus XLE). Healthcare is about 30% across GILD and JNJ. The firm's August history of 48-53% in tech is the failure this cap prevents.

**Expected effect:** The firm keeps the owner's split and default radar weights while nothing is graded. It removes the largest proven source of loss (fired floors held too long), keeps cash working, and spreads the book from 5 holdings across 3-4 themes to 8-10 holdings across at least 5 sectors. The steady sleeves fill first and the speculative sleeve opens small. The aim is to stop lagging SPY on drawdowns and earn the first graded record on the radar and the analysts.

**Rules check (Reviewer's own words):** This playbook stays long only in US-listed equities, ETFs and T-bill ETFs. It works inside Compliance's eight limits, the drawdown brake and the sleeve guard rails, and it treats the 20% and 30% caps as ceilings, not targets. It deliberately caps any single theme at 35%, forbids building one idea across several sessions, and steers away from attention- or meme-driven names such as MSTR and from newly listed names without a quant history.

## Allocation

- core: 40.0 -> 40.0
- dividend: 20.0 -> 20.0
- safe: 15.0 -> 15.0
- tactical: 15.0 -> 15.0
- speculative: 10.0 -> 10.0

## Strategy switch

Not armed - the split moves at most 5 points per sleeve this week.

## New hypotheses

- **H2** Fired-floor rule. At each close every position is checked against its floor. A fired floor is sold at that close unless the memo writes a checkable reason to hold and a review date no more than 5 sessions out. Floors are raised to entry once a position is up 20%. - expecting: No position closes more than 3% below its floor for more than one session. Over the next 4 weeks the average closed-thesis loss shrinks to under 8%, from 10.8%. (measured by judgment, checked 2027-01-02)
- **H3** Fund the under-target sleeves from SGOV. Buy dividend and core names (not only SPY) at 4-8% per session, and diversify core with at most one non-SPY holding. Idle cash stays at or below the 3% buffer at every close. - expecting: Within 4 weeks dividend reaches at least 17% with at least 2 names, and core reaches at least 32% with at least 2 holdings. Safe comes back toward 15%. Idle cash beyond the buffer averages under 1%. (measured by idle_cash, checked 2027-01-02)
- **H4** Open the speculative sleeve under strict entry rules: at most two positions of 2-4% each, radar score of at least 0.55 with sentiment and analyst among the drivers, sentiment of +0.2 or higher, two independent catalyst reports, and a -15% stop. - expecting: Speculative positions opened under these rules beat SPY over 4 weeks, and no single speculative position costs the book more than 0.6%. (measured by sleeve_excess_vs_spy, checked 2027-01-02)
- **H5** Freeze new tactical buys while tactical is above its 25% ceiling, and cap any one theme at 35% of the book. Bring tactical back into band through GILD trims on strength and XLE exits on floor or thesis, not through retagging. - expecting: Within 3 weeks tactical is at or below 25%, no theme is above 35%, and tactical still beats SPY. (measured by sleeve_excess_vs_spy, checked 2026-12-26)

## Beliefs

- B1 added: A fired invalidation floor must be acted on at the close session where it fires.
- B2 added: Every invalidation must be a price level or quant-table field that can be checke
- B3 added: Idle cash beyond the 3% buffer is a cost. SGOV is the default home for it until 
- B4 added: Floors set far below a big winner's price let it give back most of its gain. Onc
- B5 added: No BUY without the ticker's own quant row, and no memo figure from outside the t
- B6 added: Conviction-5 ideas belong at 5-8%. Cash drag never justifies a bigger single-nam
- B8 added: Concentrating the book in one theme and whipsawing in and out of a sector have b
- B10 added: The radar, ticker analysts and regime label are unproven. Signal weights stay at
- B7 added: Buying right after a resolved binary event (FDA approval) without a price check 
- B9 added: Fill sleeves with SPY in steps of 5% or less per session, and diversify core bey

## The firm is asking for

- **R1 (tool): Position reconciliation check before each session**  
  Problem: Three records disagree. The BOOK NOW snapshot for this review still shows MSFT at 14.69% and JNJ at 4.99%. The 12-04 fills show 33 MSFT sold (a full exit by the thesis record) and JNJ added to about 13%. The 12-04 allocation block shows core at 24.3% SPY against a 15.1% SPY weight in the snapshot. The 11-30 open session also lists fills '@ None' for trades that the close session then re-proposed and filled.  
  Proposal: Before every session, run a Python check that reconciles broker positions against open theses and the fill log. It should flag any position without an open thesis, any closed thesis with shares still held, and any fill without a price, and put those flags at the top of the session context.  
  Benefit: The firm stops making sizing and sleeve decisions on stale or conflicting position data. Orphan positions (like a possible leftover MSFT stake) get caught at once, before they drift for weeks the way the CEG, TSM and JPM breaches did.  
  Answer: `deploy/request.sh R1 accept|decline "note"`

---
Don't like it? Veto it - the previous playbook comes back at the next session, and next week's Reviewer is told why:

    deploy/veto_playbook.sh "your reason"
