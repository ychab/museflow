# MuseFlow

MuseFlow turns your own streaming history, exported through your GDPR right of access, into an AI taste profile. It then generates **discovery** playlists of music you don't know yet, and **rediscovery** playlists of forgotten favourites from your own past. You rate tracks in a feedback loop instead of letting an algorithm guess what you like.

It is an API for a few users, whose long flows run as background jobs on workers, plus a CLI for the operator. A
personal project and a showcase, built to explore a product idea end to end, not a public service.

```mermaid
flowchart LR
    A[Streaming history export] --> B[Import]
    B --> C[Taste profile<br/>LLM]
    C --> D[Discover<br/>new music]
    B --> R[Rediscover<br/>forgotten favourites]
    D --> E[Playlist on your provider]
    R --> E
    E --> F[Rate & Enrich<br/>genres, moods, language]
    F --> C
    F --> D
    F --> R
```

Discovery asks an LLM for new artists based on your taste profile, then lets it pick among their real tracks. Rediscovery uses no LLM at generation time: it filters your own history by rating, genre, mood, language and listening dates.

<div class="grid cards" markdown>

-   **Product**

    ---

    Why it exists, the V1 → V2 pivot, V3 (any model), V4 (an API for a few users), lessons learned.

    [:octicons-arrow-right-24: Read the product story](product/index.md)

-   **User guide**

    ---

    The API, from an account to a first job, and the operator's CLI.

    [:octicons-arrow-right-24: Get started](user-guide/index.md)

-   **Technical**

    ---

    Hexagonal architecture, API and workers, LLM pipeline, testing.

    [:octicons-arrow-right-24: Explore the internals](technical/index.md)

-   **System design**

    ---

    The principles behind the code, one per page, each taught through the MuseFlow code that applies it.

    [:octicons-arrow-right-24: Learn the principles](system-design/index.md)

-   **How this project is built with AI agents**

    ---

    Skills, subagents and conventions used to develop MuseFlow with Claude Code.

    [:octicons-arrow-right-24: AI-assisted development](technical/ai-assisted-development.md)

</div>
