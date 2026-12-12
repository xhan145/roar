"""Synthetic regression corpus for meaningful punctuation and spelling."""
import pytest

import commands
import corrections


@pytest.mark.parametrize("mode, heard, expected", [
    ("clean", "um hello Mara comma thanks for the update period",
     "Hello Mara, thanks for the update."),
    ("clean", "no no no, please do not merge.", "No no no, please do not merge."),
    ("clean", "we we should add a second note new line this stays together",
     "We should add a second note\nthis stays together"),
    ("clean", "use period_value in `a_period.new_line`", "Use period_value in `a_period.new_line`"),
    ("code", "config_value equals open bracket one comma two close bracket",
     "config_value=[one, two]"),
    ("clean", "https://example.com/period?unit=comma", "https://example.com/period?unit=comma"),
    ("clean", r"open C:\temp\period.txt", r"Open C:\temp\period.txt"),
    ("clean", 'she wrote "um, new line" exactly.', 'She wrote "um, new line" exactly.'),
    ("clean", '"C:\\Build Output\\new line.txt" is the location.',
     '"C:\\Build Output\\new line.txt" is the location.'),
    ("clean", "iPhone and PyPlot are configured.", "iPhone and PyPlot are configured."),
    ("clean", "mañana, bring 3.5 kg à Montréal.", "Mañana, bring 3.5 kg à Montréal."),
    ("raw", "um um you know slash period", "Um um you know slash period"),
    ("raw", "iPhone is unchanged", "iPhone is unchanged"),
    ("code", "wh- while dot um um", "wh- while.um um"),
])
def test_quality_corpus(mode, heard, expected):
    replacements = {"comma": ", ", "period": ".", "new line": "\n"}
    assert commands.process(heard, replacements, cleanup=True, mode=mode) == expected


def test_preferred_vocabulary_and_explicit_snippet():
    out = commands.process("um use pie plot and snippet signature", {},
                           {"signature": "Regards,\nMara"}, cleanup=True)
    assert corrections.apply(out, {"pie plot": "PyPlot"}) == "Use PyPlot and Regards,\nMara"
