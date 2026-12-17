import React from "react";
import ReactMarkdown from "react-markdown";
import { evidenceHref } from "./updates";

/**
 * Content text with its evidence links. A link written as a repository path (`docs/releases/v11.18.14.md`) opens
 * that file on GitHub; a site route (`#/research/...`) stays on the site. See updates.ts for the link format.
 */
export function EvidenceText({ children, block = false }: { children: string; block?: boolean }) {
  return (
    <ReactMarkdown
      allowedElements={block ? ["p", "ul", "li", "a", "strong", "em", "code"] : ["a", "strong", "em", "code"]}
      unwrapDisallowed
      components={{
        // The link's title is the quoted line of the file, shown when the link is pointed at.
        a({ href = "", title, children: label }) {
          const to = evidenceHref(href);
          const quote = title ? `In the file: ${title}` : undefined;
          return to.startsWith("#/") ? <a href={to} title={quote}>{label}</a>
            : <a href={to} title={quote} target="_blank" rel="noreferrer">{label}</a>;
        },
      }}
    >
      {children}
    </ReactMarkdown>
  );
}
