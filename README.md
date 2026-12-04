# pinyin_trainer

Listening drill for Mandarin syllables and tones. It opens the [StudyCLI pinyin chart](https://studycli.org/pinyin-chart/) in a browser and plays random syllables with random tones. The chart stays hidden until you choose to check the answer.

## Setup

```
pip install playwright pyyaml
```

Uses an installed Chrome or Edge. If you have neither, run `python -m playwright install chromium`.

## Usage

```
python pinyin_trainer.py
```

| Key   | Action                                   |
|-------|------------------------------------------|
| space | play a syllable / replay it              |
| enter | next syllable                            |
| s     | hide / show the chart and the last syllable |

Set the chart rows, the tones and the repeat rule in `config.yaml`. The hidden chart shows how many syllables you've heard out of the total for that setup.
