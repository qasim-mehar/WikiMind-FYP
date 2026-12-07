import type { Conversation } from "./types";

/**
 * Group conversations (not single-pair threads) by last activity,
 * newest first. CRM-1 P3 replaced the pair-per-submit model with
 * multi-turn conversations.
 */
export function groupConversations(conversations: Conversation[]) {
  const startOfToday = new Date().setHours(0, 0, 0, 0);
  const day = 24 * 60 * 60 * 1000;
  const groups = [
    { label: "Today", items: [] as Conversation[] },
    { label: "Yesterday", items: [] as Conversation[] },
    { label: "7 days", items: [] as Conversation[] },
    { label: "Older", items: [] as Conversation[] },
  ];
  const byActivity = [...conversations].sort((a, b) => {
    const byUpdated = new Date(b.updatedAt).getTime() - new Date(a.updatedAt).getTime();
    if (byUpdated !== 0) return byUpdated;
    return a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
  });
  for (const conversation of byActivity) {
    const at = new Date(conversation.updatedAt).getTime();
    if (at >= startOfToday) groups[0].items.push(conversation);
    else if (at >= startOfToday - day) groups[1].items.push(conversation);
    else if (at >= startOfToday - 7 * day) groups[2].items.push(conversation);
    else groups[3].items.push(conversation);
  }
  return groups.filter((group) => group.items.length > 0);
}

