// Tiny DOM and Ego API doubles. The production page.evaluate callbacks run in Node.
let current;
let depth;
const visit = (url) => {
  globalThis.location = new URL(url);
  current = fixture.pages[location.pathname];
  if (!current) throw Error("Unexpected navigation to " + url);
  depth = 0;
  console.log(JSON.stringify({ visit: location.pathname }));
  if (current.redirect) globalThis.location = new URL(current.redirect, url);
  if (current.navigationError) throw Error("Navigation timed out");
};
const tweetSelector = 'article[data-testid="tweet"]';
const bodySelector = '[data-testid="articleRichTextView"]';
const primary = {};
const section = {};
const visible = { getClientRects: () => [1], closest: () => primary };
const lock = {};
const profileHeader = {
  closest: () => null,
  querySelector: (selector) => selector.includes("icon-lock") ? lock : null,
};
const currentFrame = () => current.frames?.[Math.min(depth, current.frames.length - 1)] ?? {};

function tweet(row) {
  const anchor = { href: "https://x.com/" + (row.author ?? "poteto") + "/status/" + row.id };
  const time = { closest: () => anchor, dateTime: null };
  const text = { innerText: row.text ?? "Public text" };
  const quoteText = { innerText: "Protected quote text" };
  const quoteLink = { href: "https://example.com/protected-quote" };
  const outsideLink = row.link && { href: row.link };
  const quote = {
    contains: (item) => item === quoteText || item === quoteLink || item === lock,
    matches: () => true,
    querySelector: (selector) => selector.includes("icon-lock") ? lock : null,
  };
  const replyAnchor = { href: "https://x.com/poteto/status/" + row.replyTo };
  const reply = { querySelector: () => replyAnchor, querySelectorAll: () => [replyAnchor] };
  const continuation = {
    href: "https://x.com/poteto/status/" + row.threadId, innerText: "Show this thread",
  };
  const social = {
    textContent: row.social ?? "", getAttribute: () => null, querySelector: () => null,
    querySelectorAll: () => [],
  };
  return {
    innerText: text.innerText,
    closest: (selector) => selector.startsWith("section") ? section : primary,
    getAttribute: (name) => ({
      "data-conversation-id": row.conversationId ?? null,
      "data-quoted-tweet-id": row.protectedQuote ? "123" : null,
    })[name],
    querySelector: (selector) => {
      if (selector.endsWith(" time")) return time;
      if (selector.includes("UserName")) return row.protected ? profileHeader : null;
      if (selector.includes("socialContext")) return social;
      if (selector.includes("replyingTo")) return row.replyTo ? reply : null;
      return null;
    },
    querySelectorAll: (selector) => {
      if (selector.includes("quoteTweet")) return row.protectedQuote ? [quote] : [];
      if (selector.includes("tweetText")) return row.protectedQuote ? [quoteText, text] : [text];
      if (selector.includes("icon-lock")) return row.protectedQuote || row.protected ? [lock] : [];
      if (selector.includes("/status/")) return row.threadId ? [continuation] : [];
      return [anchor, ...(row.protectedQuote ? [quoteLink] : []),
        ...(outsideLink ? [outsideLink] : [])];
    },
  };
}

globalThis.document = {
  title: "X",
  body: { innerText: "" },
  querySelector(selector) {
    if (selector === bodySelector) {
      return current.article && { outerHTML: current.article };
    }
    if (selector === "article") return { outerHTML: "<article>Unrelated tweet</article>" };
    return this.querySelectorAll(selector)[0] ?? null;
  },
  querySelectorAll(selector) {
    const frame = currentFrame();
    if (selector === tweetSelector || selector === "[data-testid=tweet]") {
      return (frame.rows ?? []).map(tweet);
    }
    if (selector.includes("UserName")) return current.protected ? [profileHeader] : [];
    if (selector.includes("timelineEnd")) {
      return frame.end ? [{ ...visible, matches: () => true }] : [];
    }
    if (selector.includes("progressbar")) return frame.loading ? [visible] : [];
    if (selector === "section[aria-labelledby]") return [section];
    return [];
  },
};
globalThis.setTimeout = (callback) => callback();
const page = {
  goto: async (url) => visit(fixture.initialGate ? "https://x.com/i/flow/login" : url),
  evaluate: async (callback, args) => callback(args),
  waitForSelector: async (selector) => {
    console.log(JSON.stringify({ waited: selector }));
    if (current.selectorError || (selector === bodySelector && !current.article)) {
      throw Error("Selector timed out");
    }
  },
  mouse: { wheel: async () => { depth++; } },
};
const space = {
  spaceId: 42,
  pages: async () => fixture.unmanaged ? [] : [page],
  tabs: async () => [{ page }],
  adopt: async (tab) => {
    console.log(JSON.stringify({ adopted: tab === page }));
    return tab;
  },
  handOff: async () => console.log(JSON.stringify({ handedOff: true })),
  finish: async () => console.log(JSON.stringify({ finished: true })),
};
const taskSpace = async (value) => {
  console.log(JSON.stringify({ opened: value }));
  return space;
};
const listTaskSpaces = async () => [{ id: 42, ownership: fixture.ownership ?? "agent" }];
const takeOverTaskSpace = async (value) => {
  console.log(JSON.stringify({ tookOver: value }));
  return space;
};
const claimTaskSpace = async () => { throw Error("Unexpected claim"); };
