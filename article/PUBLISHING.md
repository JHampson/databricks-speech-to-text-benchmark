# Publishing the article on LinkedIn

The markdown renders correctly on GitHub. The LinkedIn article editor needs four manual steps.

1. **Paste the text section by section.** Headings, bold, bullet lists, and code blocks paste cleanly.
2. **Upload the images where the `![...]` lines are.** LinkedIn can't load relative paths.

   | Section | Image file |
   |---|---|
   | When does a dedicated GPU pay off? | `findings/img/break-even-0.png` |
   | How many transcriptions can run at once? | `findings/img/throughput-vs-concurrency.png` |
   | So which should you use? (first) | `findings/img/summary-wer.png`. Use the italic noise note under it as the caption. |
   | So which should you use? (second) | `findings/img/summary-cost.png` |

3. **Replace the Whisper comparison table with a screenshot.** LinkedIn articles don't support tables. Screenshot it from the GitHub rendering of this file.
4. **Check the repo link** at the end: https://github.com/JHampson/databricks-speech-to-text-benchmark
