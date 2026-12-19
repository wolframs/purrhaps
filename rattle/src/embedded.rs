// Rattle accepts feature selection in .rs modules. Both builds use the
// same interpreter, and only the demo binary carries the mystery.
#[cfg(feature = "demo")]
pub const DEMO: Option<&str> = Some(include_str!("demo.prr"));

#[cfg(not(feature = "demo"))]
pub const DEMO: Option<&str> = None;
