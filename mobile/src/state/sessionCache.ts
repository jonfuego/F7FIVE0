/** A device can sign into a different account without a process restart. The
 * React Query cache holds private responses (including admin requests and
 * notifications); clear it on any session switch. */
export function clearPrivateQueries(cache: { clear: () => void }): void {
  cache.clear();
}
