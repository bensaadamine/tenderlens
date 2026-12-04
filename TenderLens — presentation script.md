# TenderLens — presentation script

Dec 4, 2026 · @ben saad mohamed amine

## Who says what

Each person presents their own agent; Person 2 opens and Person 4 closes. About 1 to 1.5 minutes per slide, 16 slides, so about 18 to 20 minutes.

| Order | Slides | Presenter | Topic |
| --- | --- | --- | --- |
| 1 | 1–6 | Person 2 | Opening, the problem, the user, the data, the gate |
| 2 | 7–9 | Person 2 | How the system works, Agent 1 (spec auditor) |
| 3 | 10 | Person 1 | Agent 2 (supplier identity) |
| 4 | 11 | Person 3 | Agent 3 (split purchases) |
| 5 | 12 | Person 4 | Agent 4 (coordinator) |
| 6 | 13 | Person 3 | Rules assistant |
| 7 | 14–15 | Person 2 | The demo, a real case |
| 8 | 16 | Person 4 | Deployment and closing |

Tip: swapping slides 12 and 13 lets Person 3 present slides 11 and 13 in a row.

Before presenting: slide 14 still shows the old demo table. Update it to the new seven tenders first; the script below follows the new one.

## Person 2 — slides 1 to 6 (opening)

**Slide 1 — Title**

> Good morning. We are team TenderLens. Our question is simple: when the government buys something, was the competition real, or was it staged? TenderLens reads Canada's public procurement records and helps an auditor answer that question, contract by contract. One thing to keep in mind from the start: it never says "fraud". It brings evidence, and a person decides. We built four agents, and each of us will present one.

**Slide 2 — The problem**

> A tender can be published and still not be really open. We look for two patterns that leave traces in public data.
>
> The first is a brand lock-in. The specification asks for one brand, for example "Axis 6358-LE camera", and does not accept an equivalent. Then only that brand's sellers can win. The trade agreement, article 509, says a buyer must accept equivalents.
>
> The second is a split purchase. A buyer can give a goods contract without bids only up to 25,000 dollars. If one need is cut into several small contracts, each one stays under the limit and nobody competes. That is forbidden too.
>
> Things like a short bidding window or a supplier that wins often are shown as context only, never as evidence.

**Slide 3 — Our user**

> Our user is a federal auditor, not a data scientist. So the system has four jobs: put the most serious cases first, prove every reason with a quote, let a person decide, and run every week on new tenders.
>
> The strongest sentence it is allowed to write is the one on the slide: the competition "does not appear to have been genuine, for these reasons, at these locations".
>
> We also had real limits: we only see what is published after the award, nobody has labelled rigged tenders for us, and we use a free AI quota. So the expensive AI only sees what the cheap steps cannot decide.

**Slide 4 — The data**

> We use four public sources: the tender notices, the tender documents, the award notices that say who won, and nine official law texts.
>
> Exploring the data told us where the evidence is: in the documents. But half the notices publish no document, and the field that should explain a non-competitive purchase is almost always empty. So the documents are where we look.

**Slide 5 — What the data taught us**

> Two numbers changed our project. In a random sample of 102 tenders, only 2 had a real brand lock-in: about 2 percent. And our six product families give about 5 readable tenders a week.
>
> So our first idea, "too many tenders for a human", was wrong. The real value is different: clear most tenders quickly, with proof, and build a case file for the few that deserve a look. Finding few cases is a result, not a failure.

**Slide 6 — The gate**

> Before reading anything, a cheap filter we call the gate decides which tenders can be audited. A tender must be awarded, so we know the winner, and it must have documents, so we can read the specification.
>
> In our six families, that leaves 803 tenders, about one in five. The others are recorded but not read: no documents, still open, cancelled, or announced in advance to one supplier. Closed tenders with documents but no award found go to a list the auditor checks by hand.
>
> Now, how the system works.

## Person 1 — slide 10

**Slide 10 — Agent 2: supplier identity** (after Person 2's slides 7 to 9)

> The second agent answers: who won, and is it a pattern? The difficulty is that the award file writes one company in several ways, like "Agilent Technologies" and "Agilent Technologies Canada", or an old name after a rebrand. If we count them apart, we miss a supplier that wins again and again. If we merge two different companies, we invent a pattern that does not exist.
>
> So the agent looks at the names that share the winner's postal code or first word, and decides which ones are the same company. The code keeps strict limits: "same company" needs the same postal code as the winner, and a joint venture is never merged with one of its partners. Every decision is saved, and the auditor can change it.
>
> This result is used by the coordinator, and the supplier's history is shown on each case, always as context.
>
> Next, Person 3 presents the split-purchase agent.

## Person 2 — slides 7 to 9, and 14 to 15

**Slide 7 — How the system works**

> Our idea in one line: rules where we need exactness, agents where we need judgement.
>
> An agent here is an AI model that chooses its own tools, step by step, like searching the document or reading a passage. But the code always checks what it is allowed to conclude.
>
> We use two models. A large one, on Groq, for the agents. And a small local one, Gemma, that runs on the auditor's own computer: it is free and nothing leaves the machine. Every answer is saved, so any run can be replayed without internet.
>
> Every choice between a rule and an agent was measured. Now, the first agent.

**Slide 8 — Agent 1: the spec auditor**

> This agent answers one question: is this name a brand the bidder must supply, with no "or equivalent"? It works in three passes, from cheapest to most expensive.
>
> First, rules find the candidate names: a name next to a model code, a trademark sign, or words like "manufactured by". The rules clear a name only when the tender has Canada's official "Equivalent Products" clause, because by law that clause accepts an equivalent for every brand.
>
> Second, Gemma, on the auditor's computer. It reads each sentence that talks about an equivalent and says what it covers: this line, this table, or the whole tender. The code then clears the names in that part. Then Gemma gives each remaining name a letter, using the auditor's grid from a to f on the slide.
>
> Third, the Groq agent checks what Gemma flagged and what it could not decide. It searches the document, reads passages, and must quote its evidence.
>
> Only the letter f, brand required with no equivalent, becomes a finding. And the code checks that every quote is really in the document.

**Slide 9 — Agent 1: the results**

> We tested on 37 names from 37 tenders we never used to build the system. 8 of them were real lock-ins.
>
> The rules alone find 1 of the 8. Adding Gemma finds 6. The full chain, with the agent, finds all 8, with no false finding.
>
> Gemma also saves money: it cuts the names sent to the paid agent from 100 to 35, and it never cleared a real lock-in.
>
> We also tested on a family of products we never looked at, pumps: no real lock-in was wrongly cleared.
>
> Now Person 1 presents the second agent.

**Slide 14 — The demo** (after Person 3's slide 13)

> Now let's see the whole chain at work. We picked seven real tenders, each showing one situation, and ran them two ways: rules plus Gemma, then the full chain with the agents.
>
> The agents change four routes, all in the right direction. Three times, they confirm a real lock-in the first passes left open: the Axis camera, a Gamry device, and a tender asking for "an approved distributor of" one brand. And once, they correct Gemma: it read the words "Supply Arrangement" as a brand, and the agent cleared it.
>
> The other tenders stay the same: a real lock-in found by both, a list of several brands, which is allowed, and an ordinary tender with nothing to find.
>
> These tenders were chosen to test the system. Only one is a live finding, and that is the next slide.

**Slide 15 — A real case**

> This is a real case from the auditor's queue. The RCMP bought solar-powered surveillance trailers, and the specification requires an "Axis 6358-LE camera", with no equivalent.
>
> The rules raised the name. Gemma could not decide. The agent searched the tender, found that the only mention of equivalents was about something else, and gave the letter f, with the quote, in three steps.
>
> The winner is not Axis, so the case is a "watch", not an "alert". The auditor opens page 27, line 1040, sees the highlighted sentence and the rule, and decides.
>
> Person 4 will now show how the auditor uses the system.

## Person 3 — slides 11 and 13

**Slide 11 — Agent 3: split purchases**

> The third agent looks for split purchases: one need cut into several small contracts, so that each one stays under the 25,000-dollar limit for buying without competition.
>
> This agent needs no documents. It works from the award file alone, so it covers every kind of goods.
>
> It works in four steps. First, rules find groups: the same buyer and the same supplier, small contracts given without bids, within 30 days, that together go over 25,000 dollars.
>
> Second, the agent judges each group like an auditor would: split, separate, or unclear. It looks at the pair's history and at each contract's details, like the end user, the region and the reference codes.
>
> Third, the code checks its evidence. To say "split", the agent must quote words found in two of the group's titles, and those words must be rare in the pair's other contracts. If not, its answer is refused, and an unproven split stays "unclear".
>
> Fourth, a split never goes higher than "watch". The award file cannot show intent, so the auditor opens the files and decides.
>
> Now Person 4 presents the coordinator.

**Slide 13 — The rules assistant** (after Person 4's slide 12)

> Around the agents, there is one more tool: a rules assistant. The auditor can ask a legal question, like "Can a buyer split a purchase?", and get an answer from the official texts only.
>
> It works in two steps. First, it searches 917 passages from 9 official texts. It mixes two kinds of search: by keywords, and by meaning. Second, Gemma, on the auditor's computer, answers using only the 6 best passages.
>
> The code checks every quote word for word. If a quote is not really in the text, the answer is refused.
>
> We tested the search on 15 questions written like an auditor would ask them. The mixed search finds the right passage for 13 of them. We keep the mix because it also catches exact terms, like article numbers, that meaning alone can miss.
>
> It explains the texts; it never gives legal advice.
>
> Back to Person 2 for the demo.

## Person 4 — slides 12 and 16 (closing)

**Slide 12 — Agent 4: the coordinator**

> The coordinator brings everything together. It collects what the other agents found, checks every quote against its source, and decides the route of each case: alert, watch, or close.
>
> It uses three simple rules, based only on brands found in the documents. Two required brands, or a required brand that belongs to the winner: alert. One brand: watch. Anything else: close.
>
> Each rule comes from a mistake we measured. At first, we let notice signals, like a short bidding window, decide the route. They filled the queue with false cases, because they are common and usually innocent. So now they are shown as context, but they never decide.
>
> We also tried letting an AI model choose which checks to run. It made 2 false alarms, against 0 for a fixed order in code. So the coordinator has no model of its own. Agents are useful where judgement is needed, not everywhere.
>
> Now Person 3 presents the rules assistant.

**Slide 16 — Deployment** (after Person 2's slide 15)

> TenderLens runs on the auditor's computer. One command opens a local web page with four places: "To decide", "Families", "Rules", and "How it works".
>
> "To decide" is the queue, the most serious cases first: today, the Axis camera case and the possible split purchases.
>
> One button runs the weekly update: it downloads the new data and reads only the new tenders. If the free AI quota runs out, the auditor can continue with rules only. Everything is saved, so any run can be replayed.
>
> The data is kept in simple files, no database: a crash cannot break them, and every page opens in less than a second.
>
> To end in one sentence: TenderLens clears most tenders with proof, and builds a case file for the few worth a look. A person always decides.
>
> Thank you. We are happy to take your questions, and we can show the live page.
