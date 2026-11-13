# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Dmitry Moskvin (VBDUnit)
"""Тексты для смоук-проверок защиты от зацикливаний: рассказ (~5 тысяч токенов) и законные тексты, похожие на петлю.
В рассказе нет слов, по которым сценарная «модель» узнаёт пломбу стража (repeat, loop, повтор, зацикл, по кругу).

> **Оснастка — не образец: тесты не образец, копировать код из tests/ в ядро и модули запрещено.**
"""

STORY_PARAGRAPHS = (
    "The first thing the new operator noticed about the system was how quiet it was. There was no humming console, no "
    "wall of scrolling text, only a single window with a short line at the top: the concierge is ready. She typed a "
    "question about last month's invoices, pressed enter, and leaned back. Somewhere under that calm surface a kernel "
    "woke up, a feed received a message, and an agent with the role of concierge began to read. It did not answer at "
    "once. It first looked at what it was allowed to do, which tools it could call, and which of its colleagues could "
    "be asked for help. Only then did it write its first sentence back to her, and the sentence was a question of its "
    "own: which folder held the invoices, the shared one or the one on her desktop?",

    "She answered, and the concierge went to work. It did not open the files itself. Instead it created a younger agent "
    "with a narrower role, a bookkeeper that could read documents but could not send mail or delete anything, and gave "
    "it a task written in plain words. The bookkeeper received the task as the first message of its own feed. It had "
    "no memory of the conversation upstairs, no idea who the operator was, and no need to know. It only knew that "
    "somewhere above it there was a parent who expected a short, honest report, and that the report had to say what "
    "was found, what was not found, and what could not be checked at all.",

    "The bookkeeper listed the folder and found forty-one files. Thirty-eight were spreadsheets, two were scanned "
    "receipts, and one was a text file named notes that turned out to contain a shopping list. It opened the first "
    "spreadsheet through a document tool, read the totals, and wrote them down in a small table inside its own reply. "
    "Then it opened the second, and the third. By the tenth file it had noticed that two suppliers sent their invoices "
    "in euros while the rest used dollars, and it added a column for the currency so that nobody would add the numbers "
    "together by mistake later.",

    "Meanwhile the kernel kept its own counts. Every message that entered a feed was a small immutable object with a "
    "list of chunks and a little meta attached to it: who wrote it, whether a generation was still streaming into it, "
    "which module had touched it last. The kernel did not know what an invoice was and did not care. It only made sure "
    "that every change to a feed happened under its lock, that every change produced an event, and that every module "
    "which had asked to hear about such events heard about them in time, in order, and without anybody being able to "
    "slip a forged identity into the conversation.",

    "One of the modules listening to those events was the recorder. It took small snapshots of the world every few "
    "hundred milliseconds and wrote them to disk as frames, the way a camera writes a film. A full frame held the "
    "whole world; the frames between full ones held only what had changed since the previous one. If the operator "
    "later wanted to know why the report said what it said, she could open the recording, scroll back to the moment "
    "the bookkeeper read the seventh spreadsheet, and see exactly which numbers it had in front of it and which tool "
    "had given them.",

    "Another module was the inference module, which talked to the language models. It chose a provider for each agent, "
    "built a request from the agent's feed, sent it, and streamed the answer back into the feed piece by piece. It "
    "kept track of prices and of context windows, it waited politely when a provider asked it to slow down, and it "
    "could stop a generation in the middle if somebody asked it to. To the agents it was invisible. They simply wrote "
    "text, and the text appeared, and sometimes the text contained a call to a tool that another module would notice, "
    "check against the agent's rights, and run in a separate activity of its own.",

    "The recognizer was that other module. It read each finished reply of an agent and looked for the places where the "
    "model had tried to call a tool. Models wrote such calls in many different ways: in tags, in fenced blocks, in "
    "something that looked like YAML, in something that looked like a function call in Python. The recognizer knew "
    "most of these shapes and was patient with the rest. When it found a call, it checked whether the agent had the "
    "right to make it, whether every argument passed the constraints written into that right, and only then started "
    "the tool. When the check failed, it wrote back a short note in plain words explaining what went wrong.",

    "Around noon the bookkeeper finished the thirty-eighth spreadsheet. It did not try to read the scanned receipts, "
    "because its role had no tool for pictures, and it said so in its report instead of guessing. It also mentioned "
    "the shopping list, because the task had asked for everything in the folder and an honest report includes the "
    "odd things too. The report was short: a table of totals per supplier, the two currencies kept apart, a line "
    "about the receipts it could not read, and a final sentence saying that three invoices had no due date at all.",

    "The concierge received the report as a message from its child and read it carefully. It noticed the receipts and "
    "decided not to bother the operator with them yet. Instead it created a second helper, one whose role included the "
    "image tools, and asked it to read the two scans and add their totals. That helper finished in under a minute. "
    "One receipt was for a printer cartridge, the other for a team lunch. Neither had anything to do with suppliers, "
    "and the concierge noted that in a single line before putting everything together.",

    "When the answer finally appeared in the operator's window, it was three paragraphs long. The first paragraph gave "
    "the total for the month in each currency. The second listed the suppliers whose invoices were missing a due date. "
    "The third mentioned the two receipts, the shopping list, and the fact that one supplier had sent the same invoice "
    "twice under different file names, which the bookkeeper had spotted by comparing the numbers line by line. The "
    "operator read it, smiled at the shopping list, and asked a follow-up question about the duplicated invoice.",

    "That question started a new, smaller chain of work. The concierge did not need the bookkeeper any more; its feed "
    "had ended when it delivered its report, and the system had cleaned it up, keeping only the report itself in the "
    "concierge's memory. This time the concierge simply called a tool to compare the two files, saw that they were "
    "identical byte for byte, and told the operator which of them to keep. It also suggested renaming the folder so "
    "that next month's invoices would not mix with this month's, and offered to do the renaming if she agreed.",

    "She agreed, and the concierge renamed the folder. Before doing so it checked its own rights once more, because "
    "renaming was a change and changes deserved a second look. The right was there, limited to her documents and "
    "nothing else. The rename succeeded, the file module reported the new path, and the concierge passed the new path "
    "on in its answer. Nothing about the operation was remarkable, and that was precisely the point: every step was "
    "small, checked, written down, and could be explained afterwards by anyone who opened the recording.",

    "Late in the afternoon the operator closed her laptop. The concierge stayed where it was, a quiet agent in a quiet "
    "room, its feed holding the whole day's conversation in a compact form. Some of the older messages had already "
    "been condensed by the compression module into short digests, keeping the numbers and the file names exactly as "
    "they were and dropping the chatter around them. Tomorrow, when she asked about next month's budget, the concierge "
    "would not remember every word of today, but it would remember every figure that mattered, and where it came from.",

    "The next morning began with a different kind of request. The operator wanted a budget for the coming quarter, and "
    "she wanted it as a document she could send to her manager, with a chart on the second page. The concierge read "
    "the request twice. A budget meant numbers from the past, guesses about the future, and a format that somebody "
    "else would judge. It decided to split the work into three parts: gathering last quarter's figures, drafting the "
    "estimates, and producing the document with the chart. Each part went to a separate helper with its own narrow "
    "role, and each helper got a task that said exactly what to return and in which form.",

    "The first helper, a collector, went back to the renamed invoice folder and to two more folders the operator had "
    "pointed at: one with salary sheets and one with the office rent contracts. It did not need to understand them in "
    "depth. It needed to find the monthly totals, note the currency, and flag anything that looked like a one-time "
    "payment rather than a regular one. It found a deposit for a new office chair, a yearly software licence paid in "
    "January, and a refund from a supplier that had been booked as a negative expense. All three went into a separate "
    "list at the end of its report, with a short explanation of why each one did not belong in the monthly average.",

    "The second helper, an estimator, received the collector's report and the operator's own notes about planned hires. "
    "Its role allowed it to run small calculations in a sandbox but not to touch any file outside its working folder. "
    "It wrote a short script that averaged the regular costs, added the planned salaries from the month each person "
    "was expected to start, and applied a small reserve for currency changes. The script printed a table, and the "
    "estimator copied the table into its answer together with the three assumptions it had made, written so that "
    "a person without any accounting background could check them one by one.",

    "The third helper, a writer, was the only one allowed to create documents. It took the table, the assumptions, and "
    "the operator's request, and produced a two-page document. The first page held a summary in four sentences and "
    "the table itself. The second page held a bar chart of the planned monthly costs and a short paragraph under it "
    "explaining the jump in the third month, when two new people were supposed to join. The writer saved the document "
    "into the operator's folder under a name that included the quarter, so that it would sort correctly among the "
    "others she already kept there.",

    "While the helpers worked, the concierge did very little. It waited, and while it waited it did not burn tokens or "
    "poll anything; the kernel woke it when a child sent a message. This was one of the design choices the architect "
    "had insisted on from the very beginning: an agent that waits should cost nothing, and an agent that works should "
    "be able to explain what it is doing at any moment. The window showed small badges next to each helper, telling "
    "the operator which of them was thinking, which was calling a tool, and which had already finished and gone.",

    "Around eleven the estimator ran into a problem. One of the salary sheets used a comma as the decimal separator and "
    "the other used a dot, and its first calculation came out ten times too large for one person. It noticed the "
    "number looked wrong because it was larger than the whole office rent, wrote a note about the two formats, fixed "
    "the parsing, and ran the script again. The second result matched the collector's totals. The note about the "
    "separators stayed in the report, because the next person to touch those sheets would probably stumble over the "
    "same thing, and a single sentence now could save an hour later.",

    "The writer had its own small trouble. The chart tool expected the months as text labels, but the table carried them "
    "as numbers, so the first chart came out with an axis reading one, two, three. The writer looked at the picture it "
    "had produced, saw the bare numbers, and redrew the chart with the month names. It did not mention this in its "
    "report, since the final document was correct and the operator had not asked for the history of the chart. The "
    "recorder, however, kept both versions, and anybody curious about the first attempt could still find it there.",

    "By lunchtime the document was ready. The concierge opened it through a reading tool, checked that the totals on the "
    "first page matched the estimator's table, and confirmed that the chart on the second page showed the same numbers. "
    "Then it wrote to the operator: the budget is in your folder, here are the three assumptions behind it, and here "
    "is the one place where the source data was inconsistent. It attached nothing to the message itself, because the "
    "document was already where she kept such things, and a second copy in the chat would only invite confusion.",

    "The operator read the summary, opened the document, and asked one more thing: could the reserve for currency "
    "changes be shown as a separate line instead of being folded into each month? The concierge passed the request "
    "down to a fresh writer, because the previous one had already finished its task and left the system. The new "
    "writer read the old document, added the line, regenerated the chart, and saved a second version next to the first "
    "with a suffix in the name. The concierge told the operator which file was newer and why both were kept for now.",

    "In the afternoon a colleague of the operator joined the same system from another machine. He had his own concierge, "
    "in his own room, with its own rights. The two concierges never spoke to each other directly. When he asked his "
    "concierge for the budget document, it found that the file lived in a folder it was not allowed to read, and it "
    "told him so in plain words, suggesting that he ask the operator to share it. Nobody had to explain the rule to "
    "the agent; the right simply was not there, and the recognizer would have refused the call if it had tried.",

    "That evening the architect of the system looked through the day's recordings, as he often did. He was not looking "
    "for anything in particular. He scrolled through the frames, watched helpers appear and disappear, read a few of "
    "the reports, and paused on the moment the estimator caught the decimal separator problem. It was a small thing, "
    "but it was exactly the kind of thing he had built the system for: not a model that never makes mistakes, but a "
    "set of small, narrow, honest workers whose mistakes are visible, explainable, and cheap to fix.",

    "Before closing the recording he opened the settings of the guard modules, the quiet watchers that sit next to the "
    "agents and look for signs of trouble: an agent that stops answering, an agent that keeps writing the same thing, "
    "a tool that never returns. Today none of them had fired. The log showed a handful of entries where a watcher had "
    "looked twice at something and decided it was fine. He read those entries carefully, because a watcher that fires "
    "when nothing is wrong is worse than no watcher at all, and then he closed the window and went home.",
)
STORY = '\n\n'.join(STORY_PARAGRAPHS)

#: Законные тексты, похожие на петлю: модель пишет похожее, но между похожими кусками — разное.
LOOKALIKES = {
    'table': '| # | supplier | total |\n|---|---|---|\n' + '\n'.join(
        f'| {n} | Supplier {chr(65 + n % 26)}{n} | {n * 137 % 9973}.{n % 100:02d} |' for n in range(1, 121)),
    'list': '\n'.join(f'{n}. Check invoice number {1000 + n} and write down its total.' for n in range(1, 81)),
    'code': '\n'.join(f'def total_{n}(rows):\n    """Sum of column {n}."""\n    return sum(row[{n}] for row in rows)\n'
                      for n in range(1, 61)),
    'log': '\n'.join(f'2026-11-13 10:{n // 60:02d}:{n % 60:02d} INFO worker-3 processed batch {n} in {n * 7 % 97} ms'
                     for n in range(1, 151)),
    'json': '[' + ', '.join(f'{{"id": {n}, "name": "item {n}", "price": {n * 3 % 50}.99, "stock": {n * 11 % 40}}}'
                            for n in range(1, 101)) + ']',
    'poem': '\n\n'.join(f'The river runs past house number {n},\nthe lantern on the corner burns,\n'
                        f'and every night the ferry {["comes", "goes", "waits", "turns"][n % 4]} —\n'
                        f'and still the river runs.' for n in range(1, 31)),
    'rulers': '\n'.join(line for n in range(1, 13) for line in ('=' * 100, f'Report {n}', '=' * 100, '-' * 100)),
}
