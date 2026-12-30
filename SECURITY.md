# Security

Report vulnerabilities privately through GitHub's "Report a vulnerability" button on the repository's Security tab.
Please don't open a public issue for them. Fixes go into the next release only.

Report anything that lets Python code, or Blood code without `std.Unsafe`, read or write memory that it shouldn't. A `BloodTrap`
is a crash that was caught, and by itself an ordinary bug.

brongersmai and Blood are both pre-alpha. A trap leaks the memory of its call, so input that can cause one again and again can
use up a server's memory.
