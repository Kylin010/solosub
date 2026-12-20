// The caller maps the installed vocabulary to disjoint pronunciation groups.
// Only the needed frame-level log probabilities are returned. No model input
// contains text, IDs of video frames, or expected pronunciations.
use anyhow::{ensure, Result};
use ctc_forced_aligner_wgpu::Aligner;
use std::{fs, io::Write, path::Path};

#[derive(serde::Deserialize)]
struct Query {
    groups: Vec<Vec<usize>>,
    windows: Vec<(u32, u32)>,
}

pub fn run(model_dir: &Path, audio: &Path, config: &Path) -> Result<()> {
    let query: Query = serde_json::from_slice(&fs::read(config)?)?;
    ensure!(!query.groups.is_empty() && !query.windows.is_empty(), "missing score input");
    let mut wav = hound::WavReader::open(audio)?;
    let spec = wav.spec();
    ensure!(spec.channels == 1 && spec.sample_rate == 16_000 &&
            spec.sample_format == hound::SampleFormat::Int && spec.bits_per_sample == 16,
            "expected 16 kHz mono PCM");
    let model = Aligner::load(model_dir)?;
    let cfg: serde_json::Value = serde_json::from_slice(&fs::read(model_dir.join("config.json"))?)?;
    let width = cfg["vocab_size"].as_u64().unwrap_or_default() as usize;
    ensure!(width > 0, "bad model vocabulary");
    let mut seen = std::collections::HashSet::new();
    for group in &query.groups {
        ensure!(!group.is_empty() && group.iter().all(|&c| c < width && seen.insert(c)),
                "invalid token group");
    }
    let mut out = std::io::BufWriter::new(std::io::stdout().lock());
    for (start, end) in query.windows {
        ensure!(start < end && end - start <= 240_000 && end <= wav.duration(), "bad range");
        wav.seek(start)?;
        let pcm = wav.samples::<i16>().take((end-start) as usize).collect::<Result<Vec<_>,_>>()?;
        let n = pcm.len() as f64;
        let mean = pcm.iter().map(|&s| f64::from(s)).sum::<f64>() / n;
        let variance = pcm.iter().map(|&s| (f64::from(s)-mean).powi(2)).sum::<f64>() / n;
        let rms = (variance + 1e-6).sqrt();
        let samples = pcm.iter().map(|&s| ((f64::from(s)-mean)/rms) as f32).collect::<Vec<_>>();
        let scores = model.forward_pub(&samples)?;
        ensure!(!scores.is_empty() && scores.len() % width == 0, "invalid scores");
        out.write_all(&((scores.len()/width) as u32).to_le_bytes())?;
        for row in scores.chunks_exact(width) {
            for group in &query.groups {
                let peak = group.iter().map(|&i| row[i]).fold(f32::NEG_INFINITY, f32::max);
                let log_sum = peak + group.iter().map(|&i| (row[i]-peak).exp()).sum::<f32>().ln();
                ensure!(log_sum.is_finite(), "non-finite score");
                out.write_all(&log_sum.to_le_bytes())?;
            }
        }
    }
    out.flush()?;
    Ok(())
}
