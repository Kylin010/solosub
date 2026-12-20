// Single recording, two independent forced alignments. Never accepts commands or URLs.
use anyhow::{ensure, Result};
use ctc_forced_aligner_wgpu::Aligner;
use serde_json::json;
use std::{env, fs, path::PathBuf};
#[path = "../score_sounds.rs"]
mod score_sounds;
#[path = "../oneasr_segmenter.rs"]
mod tokens;

fn srt_stamp(ms: u64) -> String {
    format!(
        "{:02}:{:02}:{:02},{:03}",
        ms / 3600000,
        (ms / 60000) % 60,
        (ms / 1000) % 60,
        ms % 1000
    )
}

// File protocol for the same CPU model in the portable desktop bundles. Preserve
// user-supplied line breaks, instead of asking a subtitle generator to rewrap.
fn single(args: &[PathBuf]) -> Result<()> {
    ensure!(
        args.len() == 5
            || (args.len() == 7
                && args[5].as_os_str() == "--output-json"
                && args[6].as_os_str() == "--timeline"),
        "invalid alignment mode"
    );
    let raw = fs::read_to_string(&args[3])?;
    let model = Aligner::load(&args[1])?;
    let out = model.align(&args[2], &raw, Some(30.), 2., None)?;
    let base = args[4].join(
        args[2]
            .file_stem()
            .ok_or_else(|| anyhow::anyhow!("no recording name"))?,
    );
    if args.len() == 7 {
        let words = normal_words(out.words)?;
        fs::write(
            base.with_extension("aligned.timeline.json"),
            serde_json::to_vec(&json!({"words":words}))?,
        )?;
        fs::write(
            base.with_extension("aligned.json"),
            serde_json::to_vec(&json!({"duration":out.duration}))?,
        )?;
    } else {
        // The word view excludes the alignment lattice's synthetic boundary
        // symbols. It carries all spoken characters, in source order.
        let mut tokens = out.words.iter().flat_map(|t| {
            t.text
                .chars()
                .filter(|c| c.is_alphanumeric())
                .map(move |c| (c, t.start, t.end))
        });
        let mut srt = String::new();
        let mut previous = 0;
        for (n, line) in raw.lines().filter(|s| !s.trim().is_empty()).enumerate() {
            let mut first = None;
            let mut last = 0.0;
            for expected in line.chars().filter(|c| c.is_alphanumeric()) {
                let (ch, a, b) = tokens
                    .next()
                    .ok_or_else(|| anyhow::anyhow!("incomplete character alignment"))?;
                ensure!(
                    ch.to_lowercase().eq(expected.to_lowercase()),
                    "character mismatch at cue {}",
                    n + 1
                );
                first.get_or_insert(a);
                last = b;
            }
            let start = ((first.ok_or_else(|| anyhow::anyhow!("cue {} has no speech", n + 1))?
                * 1000.)
                .round() as u64)
                .max(previous);
            let end = (last * 1000.).round() as u64;
            ensure!(end > start, "invalid speech interval at cue {}", n + 1);
            srt.push_str(&format!(
                "{}\n{} --> {}\n{}\n\n",
                n + 1,
                srt_stamp(start),
                srt_stamp(end),
                line.trim()
            ));
            previous = end;
        }
        ensure!(
            tokens.next().is_none() && !srt.is_empty(),
            "incomplete recording"
        );
        fs::write(base.with_extension("aligned.srt"), srt)?;
    }
    Ok(())
}

fn normal_words(words: Vec<ctc_forced_aligner_wgpu::WordSpan>) -> Result<Vec<serde_json::Value>> {
    let mut tokens_in = Vec::new();
    for w in words {
        let s = w.text.trim();
        if s.is_empty() {
            continue;
        }
        let a = w.start.max(0.);
        let b = w.end.max(a);
        tokens_in.push(tokens::WordToken {
            word: s.to_string(),
            start: (a * 1000.).round() / 1000.,
            end: (b * 1000.).round() / 1000.,
        });
    }
    ensure!(!tokens_in.is_empty(), "empty alignment");
    Ok(tokens::normalize_word_tokens(tokens_in)
        .into_iter()
        .map(|w| json!({"text":w.word,"start":w.start,"end":w.end}))
        .collect())
}

fn main() -> Result<()> {
    let args: Vec<PathBuf> = env::args_os().skip(1).map(PathBuf::from).collect();
    if args.first().is_some_and(|a| a.as_os_str() == "--single") {
        return single(&args);
    }
    if args.len() == 4 && args[0].as_os_str() == "--score-sounds" {
        return score_sounds::run(&args[1], &args[2], &args[3]);
    }
    ensure!(args.len() == 3, "expected model, recording, and two texts");
    let texts: [String; 2] = serde_json::from_slice(&fs::read(&args[2])?)?;
    let model = Aligner::load(&args[0])?;
    let mut tracks = Vec::new();
    for text in texts {
        let result = model.align(&args[1], &text, Some(30.), 2., None)?;
        let normalized = normal_words(result.words)?;
        tracks.push(json!({"words":normalized}));
    }
    println!("{}", json!({"v":1,"tracks":tracks}));
    Ok(())
}
