/*
 * SPDX-FileCopyrightText: 2026 CESNET z.s.p.o.
 * SPDX-License-Identifier: MIT
 */

import { render } from "@testing-library/react";
import { AccessMessage } from "./AccessMessage";

it.each([
  ["2050-01-31", "January 31, 2050"],
  ["1", "???"],
  ["2050-13-01", "???"],
  ["", "???"],
  [undefined, "???"],
])("shows the embargo date %p as %p", (until, expected) => {
  const access = {
    record: "public",
    files: "restricted",
    embargo: { active: true, until },
  };

  const { getByTestId } = render(
    <AccessMessage access={access} accessCommunity="public" />
  );

  expect(getByTestId("access-message").textContent).toContain(
    `On ${expected} the files`
  );
});
