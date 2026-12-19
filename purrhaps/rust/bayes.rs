// Shared by the Rattle interpreter and emitted Rust. A zero is impossible.
// Small positive probabilities stay possible, even when display rounds to zero.
#[derive(Clone)]
pub struct Distribution {
    logs: Vec<Option<f64>>,
}

fn valid(xs: &[f64]) -> bool {
    xs.iter().all(|p| (0.0..=1.0).contains(p))
}

impl Distribution {
    pub fn new(probabilities: &[f64]) -> Result<Self, &'static str> {
        if probabilities.len() < 2
            || !valid(probabilities)
            || (probabilities.iter().sum::<f64>() - 1.0).abs() > 1e-12
        {
            return Err("prior probabilities must be in [0,1] and sum to one");
        }
        let logs = probabilities
            .iter()
            .map(|p| if *p == 0.0 { None } else { Some(p.ln()) })
            .collect();
        Ok(Self { logs })
    }

    pub fn update(&self, likelihoods: &[f64]) -> Result<(Self, Vec<f64>), &'static str> {
        if likelihoods.len() != self.logs.len() || !valid(likelihoods) {
            return Err("expected one likelihood in [0,1] per hypothesis");
        }
        let mut logs = Vec::new();
        let mut peak: Option<f64> = None;
        for (prior, p) in self.logs.iter().zip(likelihoods) {
            let weight = match prior {
                Some(x) if *p > 0.0 => {
                    let joint = *x + p.ln();
                    peak = Some(peak.unwrap_or(joint).max(joint));
                    Some(joint)
                }
                _ => None,
            };
            logs.push(weight);
        }
        let max = peak.ok_or("evidence has zero probability under the prior")?;
        let mut scores = Vec::new();
        for log in &mut logs {
            if let Some(x) = log {
                *x -= max;
                scores.push(x.exp());
            } else {
                scores.push(0.0);
            }
        }
        let total: f64 = scores.iter().sum();
        for p in &mut scores {
            *p /= total;
        }
        Ok((Self { logs }, scores))
    }
}
