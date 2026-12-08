# User guide

MuseFlow is used two ways, on the same data:

- **[The API](api.md)**: how the users reach MuseFlow, each logged in to their own account; the long flows run as
  jobs, in the background.
- **[The CLI](cli/index.md)**: the operator's tool, run on the server. It acts on any user, named by `--email`, without
  logging in, and runs each flow in the foreground.

Both start from the same file: the user's [Spotify data export](spotify-data-export.md).
