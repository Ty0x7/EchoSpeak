import React from "react";
import ReactMarkdown from "react-markdown";
import { evidenceHref } from "./updates";

/**
 * Content text with its evidence links. A link written as a repository path (`docs/releases/v11.18.14.md`) opens
 * that file on GitHub; a site route (`#/research/...`) stays on the site.
 */
export function EvidenceText({ children, block = false }: { children: string; block?: boolean }) {
  return (
    <ReactMarkdown
      allowedElements={block ? ["p", "ul", "li", "a", "strong", "em", "code"] : ["a", "strong", "em", "code"]}
      unwrapDisallowed
      components={{
        a({ href = "", children: label }) {
          const to = evidenceHref(href);
          return to.startsWith("#/") ? <a href={to}>{label}</a> : <a href={to} target="_blank" rel="noreferrer">{label}</a>;
        },
      }}
    >
      {children}
    </ReactMarkdown>
  );
}
