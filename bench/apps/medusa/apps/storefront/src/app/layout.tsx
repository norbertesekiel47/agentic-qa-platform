import { benchFlagList } from "@lib/bench-flags"
import { getBaseURL } from "@lib/util/env"
import { Metadata } from "next"
import "styles/globals.css"

export const metadata: Metadata = {
  metadataBase: new URL(getBaseURL()),
}

export default function RootLayout(props: { children: React.ReactNode }) {
  return (
    <html lang="en" data-mode="light">
      <head>
        <link rel="ucp" href="/.well-known/ucp" />
        {/* The benchmark's active flags, as data: nothing runs it (ADR-0022). */}
        <script
          id="app-flags"
          type="application/json"
          dangerouslySetInnerHTML={{ __html: JSON.stringify(benchFlagList()) }}
        />
      </head>
      <body>
        <main className="relative">{props.children}</main>
      </body>
    </html>
  )
}
