<!--
SPDX-FileCopyrightText: mathspec contributors
SPDX-License-Identifier: CC-BY-4.0
-->

# Spec API

`mathspec.spec` contains the file as written: `Spec`, the class of each entry
in its sections, and the operator names that an expression may call. The
module also exports `is_name`, which returns whether `to_spec` accepts a string
as an entry's name in every section. This page lists every name that the module exports, in
alphabetical order.

<!-- prettier-ignore-start -->

::: mathspec.spec
    options:
      show_root_heading: false
      show_root_toc_entry: false
      heading_level: 2
      members_order: alphabetical

<!-- prettier-ignore-end -->

!!! info "See also"

    - [`to_spec`](api.md#mathspec.to_spec), which returns a `Spec`
    - [reading a spec and its program](reading.md), for what a tool reads from a
      `Spec`
    - [Program API](program.md), for what the file means
