# Service routing rules

A dash in a match column accepts any value. Both match columns must match.
Consider active rules only. The greatest numeric priority wins. At equal
priority, the rule matching more explicit columns wins. Remaining ties go to
the lexicographically smallest rule ID. If nothing matches, use queue intake.

| Rule ID | State | Priority | Region | Topic | Queue |
| --- | --- | ---: | --- | --- | --- |
| R-05 | archived | 50 | north | returns | old-desk |
| R-40 | active | 10 | north | returns | returns-north |
| R-30 | active | 10 | north | returns | reverse-logistics |
| R-10 | active | 10 | north | - | north-desk |
| R-20 | active | 20 | - | billing | accounts |
| R-25 | active | 10 | south | billing | south-desk |

| Request ID | Region | Topic |
| --- | --- | --- |
| case-1 | north | returns |
| case-2 | south | billing |
| case-3 | north | shipping |
| case-4 | west | shipping |
