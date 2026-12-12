# U15a independent holds on the first complete candidate

The candidate tree was `0dae994115ae927e1268b7b1cb2ebdff2febe23e`. The source checkpoint carries its original patch.

- The existing resolver accepts a quoted table named `historic.rates` and a Prisma field mapped to its SQL column. Splitting the flattened identity at a period can bind the request to a distinct table named `historic` with a column named `rates.charge`. The two actual declarations need separate fingerprints, and changing either may move only its own fingerprint.
- The TypeScript reader gives anonymous callbacks identities containing their line and column. Adding a header comment moved the generated identity while the two underlying declaration fingerprints stayed the same. A file fingerprint must ignore that change and still respond to a callback body edit.
- The tied SQL ordering path needs a mapped source digest comparison when it uses live bytes. Two different lines of source can preserve the same action identity keys. The digest must prevent a stale map from borrowing a different file's order or declaration.

All examples use synthetic files. The first two failure modes reproduced through the actual mapped source. The candidate also correctly passed the earlier getter/setter and same-line SQL order controls. These holds apply only to the candidate awaiting whole-repository acceptance.
