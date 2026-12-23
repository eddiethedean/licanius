// Share one predicate across the three peer adapters. This mirrors the
// per-string check used by the installed validator before batching.
export function wellFormed(text: string): boolean {
  if (text.length <= 32) {
    let bits = 0;
    for (let i = 0; i < text.length; i++) bits |= text.charCodeAt(i);
    if ((bits & 0xd800) !== 0xd800) return true;
  }
  return text.isWellFormed();
}
