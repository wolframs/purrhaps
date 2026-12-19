//! Runtime support for programs lowered to standalone Rust.
use super::*;
use bayes::Distribution;

pub(super) struct Reading {
    current: Sample,
    distribution: Option<Distribution>,
}

fn invalid(message: &str) -> Fault {
    Fault {
        kind: "BayesianUpdateException".into(),
        message: message.into(),
        line: None,
    }
}

fn numbers(value: &J) -> Res<Vec<f64>> {
    let bad = || invalid("expected a list of probabilities");
    value
        .as_array()
        .ok_or_else(bad)?
        .iter()
        .map(|x| x.as_f64().ok_or_else(bad))
        .collect()
}

fn posterior(options: &J, scores: &[f64], observation: &Sample) -> Res<Sample> {
    if observation.confidence != 1.0 {
        return Err(invalid("Bayesian inputs must be certain"));
    }
    let xs = options
        .as_array()
        .ok_or_else(|| invalid("expected a list of hypotheses"))?;
    if xs.len() != scores.len() || xs.len() < 2 {
        return Err(invalid("expected one prior probability per hypothesis"));
    }
    let mut best = 0;
    for (i, x) in xs.iter().enumerate() {
        if xs[..i].iter().any(|other| strict_equal(x, other)) {
            return Err(invalid("hypotheses must be distinct"));
        }
        if scores[i] > scores[best] {
            best = i;
        }
    }
    let mut s = Sample::new(xs[best].clone());
    s.confidence = scores[best];
    s.gate_confidence = s.confidence;
    s.citations = observation.citations.clone();
    s.decision = Some(json!({"kind":"bayes", "options":options, "selected":s.data,
                             "input":observation.data, "scores":scores}));
    Ok(s)
}

pub(super) fn entry(s: &Sample) -> J {
    let mut result = json!({"value":s.data, "confidence":s.confidence, "decision":s.decision, "citations":s.citations});
    if !s.fields.is_empty() && s.data.is_object() {
        result["fields"] = J::Object(
            s.fields
                .iter()
                .map(|(k, v)| (k.clone(), entry(v)))
                .collect(),
        );
    }
    result
}

impl Sample {
    pub(super) fn plain_key(&self) -> bool {
        self.gate_confidence == 1.0
            && !self.generative
            && self.decision.is_none()
            && self.resolution.is_none()
    }
}

impl Rt {
    pub fn belief(
        &mut self,
        scope: Scope,
        name: &str,
        typ: &str,
        expr: Expr,
        line: usize,
        id: usize,
    ) -> Res<()> {
        let t = typ.to_owned();
        let value = maybe(
            move |rt, reader| {
                let key = (rt.perspective.clone(), id);
                if let Some(readings) = rt.beliefs.get(&key) {
                    return Ok(readings.last().unwrap().current.clone());
                }
                let input = rt.eval(expr, scope)?;
                let seed = rt.force(&input, reader)?;
                let (current, distribution) = if let Some(options) = seed.data.get("hypotheses") {
                    let scores = numbers(&seed.data["probabilities"])?;
                    let weights = Distribution::new(&scores).map_err(invalid)?;
                    let s = posterior(options, &scores, &seed)?;
                    for x in options.as_array().unwrap() {
                        typed(Sample::new(x.clone()), &t)?;
                    }
                    (s, Some(weights))
                } else {
                    typed(seed.clone(), "DecisionInput")?;
                    for x in seed.data["options"].as_array().unwrap() {
                        typed(Sample::new(x.clone()), &t)?;
                    }
                    (rt.read_sample(seed, &t, line, true)?, None)
                };
                rt.beliefs.insert(
                    key,
                    vec![Reading {
                        current: current.clone(),
                        distribution,
                    }],
                );
                Ok(current)
            },
            false,
        );
        if let V::Maybe(cell) = &value {
            cell.borrow_mut().belief = Some((id, typ.into(), line));
        }
        self.define(scope, name, Binding::Value(value))
    }

    pub(super) fn belief_call(&mut self, scope: Scope, name: &str, args: &[V]) -> Res<V> {
        if self.worker {
            return fail("AsyncError", "freeze a belief before async");
        }
        if args.len() != if name == "history" { 1 } else { 2 } {
            return fail(
                "TypeError",
                "expected history(belief) or revise(belief, evidence)",
            );
        }
        let V::Maybe(cell) = &args[0] else {
            return fail("TypeError", "expected a belief, not a snapshot");
        };
        let (id, typ, line) = cell
            .borrow()
            .belief
            .clone()
            .ok_or_else(|| type_fault("expected a belief"))?;
        let key = (self.perspective.clone(), id);
        let previous = self.force(&args[0], scope)?;
        if name == "history" {
            let readings = &self.beliefs[&key];
            let mut fields = BTreeMap::new();
            let mut entries = Vec::new();
            for (i, r) in readings.iter().enumerate() {
                let mut item = r.current.clone();
                item.data = entry(&item);
                entries.push(item.data.clone());
                fields.insert(i.to_string(), item);
            }
            let samples = readings
                .iter()
                .rev()
                .map(|r| V::Certain(r.current.clone()))
                .collect();
            let mut result = self.lift(samples, move |_| Ok(J::Array(entries.clone())))?;
            if let V::Certain(s) = &mut result {
                s.fields = fields;
            }
            return Ok(result);
        }
        let observation = self.force(&args[1], scope)?;
        let decision = previous.decision.as_ref().unwrap();
        let options = &decision["options"];
        let (current, distribution) = match &self.beliefs[&key].last().unwrap().distribution {
            Some(weights) => {
                let (weights, scores) = weights
                    .update(&numbers(&observation.data)?)
                    .map_err(invalid)?;
                let mut s = posterior(options, &scores, &observation)?;
                s.citations = citations(&s.citations, &previous.citations);
                (s, Some(weights))
            }
            None => {
                let mut seed = observation;
                seed.data = json!({"question":decision["input"]["question"], "options":options, "context":seed.data});
                (self.read_sample(seed, &typ, line, true)?, None)
            }
        };
        self.beliefs.get_mut(&key).unwrap().push(Reading {
            current: current.clone(),
            distribution,
        });
        Ok(V::Certain(current))
    }

    pub(super) fn record(&mut self, scope: Scope, args: Vec<V>) -> Res<V> {
        let mut fields = BTreeMap::new();
        let mut data = serde_json::Map::new();
        if args.len() % 2 != 0 {
            return fail("TypeError", "recordOf expects key to value entries");
        }
        for pair in args.chunks(2) {
            let key = self.force(&pair[0], scope)?;
            let k = key
                .data
                .as_str()
                .ok_or_else(|| type_fault("expected String"))?;
            if !key.plain_key() || data.contains_key(k) {
                return fail("TypeError", "record keys must be distinct, certain strings");
            }
            let value = self.force(&pair[1], scope)?;
            data.insert(k.to_owned(), value.data.clone());
            fields.insert(k.to_owned(), value);
        }
        let values = fields.values().cloned().map(V::Certain).collect();
        let mut result = self.lift(values, move |_| Ok(J::Object(data.clone())))?;
        if let V::Certain(s) = &mut result {
            s.fields = fields;
        }
        Ok(result)
    }

    pub fn confidence(&mut self, scope: Scope, v: V, body: Block) -> Res<Option<V>> {
        let V::Certain(sample) = &v else {
            return fail("TypeError", "confidence needs a definite value; use !!");
        };
        self.collapse(&v, scope)?;
        let n = sample
            .data
            .as_f64()
            .filter(|x| (0.0..=1.0).contains(x))
            .ok_or_else(|| type_fault("confidence must be between 0 and 1"))?;
        let old = std::mem::replace(&mut self.threshold, n);
        let child = self.child(scope, "confidence");
        let result = body(self, child);
        self.threshold = old;
        result
    }

    pub fn perspective(&mut self, scope: Scope, v: V, body: Block) -> Res<Option<V>> {
        let V::Certain(sample) = &v else {
            return fail("TypeError", "perspective needs a definite value; use !!");
        };
        self.collapse(&v, scope)?;
        let who = sample
            .data
            .as_str()
            .filter(|s| !s.trim().is_empty())
            .ok_or_else(|| type_fault("perspective must be a nonempty String"))?;
        let old = std::mem::replace(&mut self.perspective, who.into());
        let child = self.child(scope, "perspective");
        let result = body(self, child);
        self.perspective = old;
        result
    }
}
