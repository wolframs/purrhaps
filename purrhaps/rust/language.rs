//! Control flow and first-class values for the generated Rust functions.
use super::*;
use std::thread;

impl Function {
    pub(super) fn new(
        name: &str,
        params: Vec<(&str, &str)>,
        typ: &str,
        body: Block,
        closure: Scope,
        constructor: bool,
    ) -> Res<Self> {
        let mut seen = std::collections::HashSet::new();
        for (p, _) in &params {
            if !seen.insert(*p) || (constructor && *p == "this") {
                return fail("NameError", format!("duplicate parameter '{p}'"));
            }
        }
        Ok(Self {
            name: name.into(),
            constructor,
            params: params
                .into_iter()
                .map(|(n, t)| (n.into(), t.into()))
                .collect(),
            typ: typ.into(),
            body,
            closure,
        })
    }
}

impl Rt {
    pub fn lambda(&self, scope: Scope, params: Vec<(&str, &str)>, body: Block) -> Res<V> {
        Ok(V::Callable(Function::new(
            "lambda", params, "", body, scope, false,
        )?))
    }

    pub fn class(
        &mut self,
        scope: Scope,
        name: &str,
        fields: Vec<(&str, &str)>,
        body: Block,
    ) -> Res<()> {
        let constructor = Function::new(name, fields, name, body, scope, true)?;
        self.define(scope, name, Binding::Value(V::Callable(constructor)))
    }

    pub fn invoke(&mut self, target: V, values: Vec<V>) -> Res<V> {
        let V::Callable(f) = target else {
            return fail("TypeError", "value is not callable");
        };
        if values.len() != f.params.len() {
            return fail(
                "TypeError",
                format!(
                    "{} expects {} arguments, got {}",
                    f.name,
                    f.params.len(),
                    values.len()
                ),
            );
        }
        let child = self.child(f.closure, &f.name);
        for ((name, typ), v) in f.params.iter().zip(values) {
            let v = self.checked(f.closure, v, typ)?;
            self.define(child, name, Binding::Value(v))?;
        }
        if f.constructor {
            // The parser limits the class body to method declarations. Each
            // method closes over this instance's immutable field bindings.
            let object = V::Instance(f.name, child);
            self.define(child, "this", Binding::Value(object.clone()))?;
            (f.body)(self, child)?;
            return Ok(object);
        }
        let result = (f.body)(self, child)?.unwrap_or_else(|| definite(J::Null));
        self.checked(f.closure, result, &f.typ)
    }

    pub(super) fn member(&self, object: Scope, name: &str) -> Res<V> {
        // Never fall through to the constructor's enclosing scope.
        match self.envs[object].values.get(name) {
            Some(Binding::Value(v)) if name != "this" => v.clone().available(),
            _ => fail("TypeError", format!("no member '{name}'")),
        }
    }

    pub fn assign(&mut self, scope: Scope, name: &str, expr: Expr) -> Res<()> {
        let mut owner = scope;
        let typ = loop {
            match self.envs[owner].values.get(name) {
                Some(Binding::Variable(typ, _)) => break typ.clone(),
                Some(_) => return fail("TypeError", format!("'{name}' is immutable")),
                None => match self.envs[owner].parent {
                    Some(p) => owner = p,
                    None => return fail("NameError", format!("unknown name '{name}'")),
                },
            }
        };
        let value = self.eval(expr, scope)?;
        let value = self.checked(owner, value, &typ)?;
        // A captured scope may acquire more bindings before the iteration
        // ends. Keep the whole iteration if a lexical reference can escape.
        if matches!(value, V::Instance(..) | V::Callable(_) | V::Maybe(_)) {
            self.captures += 1;
        }
        self.envs[owner]
            .values
            .insert(name.into(), Binding::Variable(typ, value));
        Ok(())
    }

    fn reclaim(&mut self, start: usize, captures: usize) {
        if self.captures != captures {
            return;
        }
        // Scope slots are reusable only after invalidating per-reader caches.
        // The labels shown by .owner use a separate monotonic counter.
        for (id, env) in self.envs.drain(start..).enumerate() {
            for cell in env.cached.into_iter().filter_map(|weak| weak.upgrade()) {
                cell.borrow_mut().cache.remove(&(start + id));
            }
        }
    }

    pub fn while_loop(&mut self, scope: Scope, condition: Expr, body: Block) -> Res<Option<V>> {
        loop {
            let start = self.envs.len();
            let captures = self.captures;
            let value = self.eval(condition, scope)?;
            let v = self.collapse(&value, scope)?;
            let test = typed(self.force(&v, scope)?, "Bool")?;
            if test.data != J::Bool(true) {
                self.reclaim(start, captures);
                return Ok(None);
            }
            let child = self.child(scope, "while");
            if let Some(value) = body(self, child)? {
                return Ok(Some(value));
            }
            self.reclaim(start, captures);
        }
    }

    pub fn for_loop(&mut self, scope: Scope, name: &str, list: V, body: Block) -> Res<Option<V>> {
        let list = self.collapse(&list, scope)?;
        let V::Certain(mut sample) = list else {
            unreachable!()
        };
        let J::Array(items) = sample.data.take() else {
            return fail("TypeError", "for requires a list");
        };
        let mut entries = std::mem::take(&mut sample.fields);
        for (i, item) in items.into_iter().enumerate() {
            let captures = self.captures;
            let child = self.child(scope, "for");
            let element = if entries.is_empty() {
                let mut element = sample.clone();
                element.data = item;
                element
            } else {
                entries.remove(&i.to_string()).unwrap()
            };
            self.define(child, name, Binding::Value(V::Certain(element)))?;
            if let Some(value) = body(self, child)? {
                return Ok(Some(value));
            }
            self.reclaim(child, captures);
        }
        Ok(None)
    }

    pub fn raise(&mut self, scope: Scope, value: V) -> Res<Option<V>> {
        let value = self.collapse(&value, scope)?;
        fail("Exception", display(&self.force(&value, scope)?.data))
    }

    pub fn attempt(
        &mut self,
        scope: Scope,
        body: Block,
        name: &str,
        handler: Block,
    ) -> Res<Option<V>> {
        let child = self.child(scope, "try");
        match body(self, child) {
            Ok(result) => Ok(result),
            Err(e) => {
                let child = self.child(scope, "catch");
                let record = json!({"kind":e.kind, "message":e.message, "line":e.line});
                self.define(child, name, Binding::Value(definite(record)))?;
                handler(self, child)
            }
        }
    }
}

// A snapshot contains only Send data. A recipe may reference the parent's
// caches or oracle configuration, so it remains inaccessible, even if reached
// indirectly through a closure or an instance method.
enum Captured {
    Data(Sample),
    Function(Function),
    Instance(String, Scope),
    Unavailable,
}

impl V {
    fn capture(&self) -> Captured {
        match self {
            V::Certain(s) => Captured::Data(s.clone()),
            V::Callable(f) => Captured::Function(f.clone()),
            V::Instance(name, scope) => Captured::Instance(name.clone(), *scope),
            _ => Captured::Unavailable,
        }
    }

    pub(super) fn available(self) -> Res<V> {
        match self {
            V::Unavailable => fail("AsyncError", "async requires deterministic inputs"),
            _ => Ok(self),
        }
    }
}

struct Snapshot {
    label: String,
    parent: Option<Scope>,
    bindings: Vec<(String, Option<String>, Captured)>,
}

impl Snapshot {
    fn capture(env: &Env) -> Self {
        let bindings = env
            .values
            .iter()
            .map(|(name, binding)| {
                let (typ, v) = match binding {
                    Binding::Variable(typ, v) => (Some(typ.clone()), v),
                    Binding::Value(v) => (None, v),
                };
                (name.clone(), typ, v.capture())
            })
            .collect();
        Self {
            label: env.label.clone(),
            parent: env.parent,
            bindings,
        }
    }

    fn restore(self) -> Env {
        let values = self
            .bindings
            .into_iter()
            .map(|(name, typ, input)| {
                let value = match input {
                    Captured::Data(s) => V::Certain(s),
                    Captured::Function(f) => V::Callable(f),
                    Captured::Instance(name, scope) => V::Instance(name, scope),
                    Captured::Unavailable => V::Unavailable,
                };
                let binding = match typ {
                    Some(t) => Binding::Variable(t, value),
                    None => Binding::Value(value),
                };
                (name, binding)
            })
            .collect();
        Env {
            label: self.label,
            parent: self.parent,
            values,
            cached: vec![],
        }
    }
}

pub enum Task {
    Running(thread::JoinHandle<Res<Sample>>),
    Done(Res<Sample>),
}

fn async_error(message: &str) -> Fault {
    Fault {
        kind: "AsyncError".into(),
        message: message.into(),
        line: None,
    }
}

impl Rt {
    pub fn spawn(&self, scope: Scope, args: &[Expr]) -> Res<V> {
        let &[expr] = args else {
            return fail("TypeError", "async(expression) takes exactly one argument");
        };
        if self.worker {
            return fail("AsyncError", "nested async is unavailable");
        }
        let snapshot: Vec<_> = self.envs.iter().map(Snapshot::capture).collect();
        let next_label = self.next_label;
        let threshold = self.threshold;
        let perspective = self.perspective.clone();
        let worker = thread::Builder::new()
            .stack_size(8 * 1024 * 1024)
            .spawn(move || {
                let mut rt = Rt::new("", 0, 0, vec![], Duration::ZERO);
                rt.worker = true;
                rt.threshold = threshold;
                rt.perspective = perspective;
                rt.envs = snapshot.into_iter().map(Snapshot::restore).collect();
                rt.next_label = next_label;
                match rt.eval(expr, scope)? {
                    V::Certain(result) => Ok(result),
                    _ => fail("AsyncError", "async requires a deterministic data result"),
                }
            })
            .map_err(|_| async_error("cannot start async worker"))?;
        Ok(V::Task(Rc::new(RefCell::new(Task::Running(worker)))))
    }

    pub(super) fn wait(&self, values: Vec<V>) -> Res<V> {
        let [V::Task(task)] = values.as_slice() else {
            return fail("TypeError", "await requires one task");
        };
        let mut state = task.borrow_mut();
        if let Task::Done(result) = &*state {
            return result.clone().map(V::Certain);
        }
        let failed = Err(async_error("async worker failed"));
        let Task::Running(worker) = std::mem::replace(&mut *state, Task::Done(failed.clone()))
        else {
            unreachable!()
        };
        let result = worker.join().unwrap_or(failed);
        *state = Task::Done(result.clone());
        result.map(V::Certain)
    }
}
