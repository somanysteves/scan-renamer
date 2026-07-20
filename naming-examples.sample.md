# Naming examples

Copy this file to `naming-examples.md` and replace the examples with your own.
That file is gitignored, so your household's real names stay off GitHub.

Everything below is injected verbatim into the prompt Claude sees, so write it
as instructions to a reader. Concrete before/after pairs teach the register far
better than adjectives like "concise" do.

---

Examples of the target style:

    2026-07-06 Alex IRS CP14E Notice - Balance Due 2025 Taxes.pdf
      -> date 2026-07-06 | subject Alex
         detail "IRS CP14E Notice - Balance Due 2025 Taxes"

    2026-06-22 Rusty Best Vet (Dr Silva) Invoice 595463.pdf
      -> date 2026-06-22 | subject Rusty
         detail "Best Vet (Dr Silva) Invoice 595463"

    2024-05 Alex Ford Recall 24N05 Mach-E Door Hem.pdf
      -> date 2024-05 (only a month shown on the page) | subject Alex
         detail "Ford Recall 24N05 Mach-E Door Hem"

    Photo - Cat in the Hat Photobooth.jpg
      -> kind photo | date null | subject null
         detail "Cat in the Hat Photobooth"

Use the SHORT FAMILIAR name a household member would say, never the full legal
name printed on the page:

    "Alex", not "Alexandra Fairbanks"
    "Rusty", not "Russell J Fairbanks III"   (a pet's calling name)

Use the issuer's short common name, not its legal name:

    "Acacia Vet", not "Acacia Animal Hospital"
    "State DOH", not "State Department of Health"

Drop filler words that add nothing:

    "Ford Recall 24N08", not "Ford Customer Satisfaction Program 24N08 Notice"
    "Chewy Simparica Trio", not "Chewy Pharmacy Carton Content Label - Simparica"
