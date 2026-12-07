import type { Thread } from "./types";

export function groupThreads(threads: Thread[]) {
  const startOfToday = new Date().setHours(0, 0, 0, 0);
  const day = 24 * 60 * 60 * 1000;
  const groups = [
    { label: "Today", items: [] as Thread[] },
    { label: "Yesterday", items: [] as Thread[] },
    { label: "7 days", items: [] as Thread[] },
    { label: "Older", items: [] as Thread[] },
  ];
  for (const thread of [...threads].sort(
    (a, b) => new Date(b.createdAt).getTime() - new Date(a.createdAt).getTime(),
  )) {
    const at = new Date(thread.createdAt).getTime();
    if (at >= startOfToday) groups[0].items.push(thread);
    else if (at >= startOfToday - day) groups[1].items.push(thread);
    else if (at >= startOfToday - 7 * day) groups[2].items.push(thread);
    else groups[3].items.push(thread);
  }
  return groups.filter((group) => group.items.length > 0);
}
