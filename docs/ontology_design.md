# Ontology Design

File: `knowledge/ontology/campus_ontology.owl` (OWL 2, RDF/XML, version 3.0.0).
Validator: `knowledge/ontology/validate_ontology.py` (rdflib; no separate reasoning service).

## 1. What each layer is for

| Layer | What it is | Used at request time? |
|---|---|---|
| **Ontology (OWL 2)** | Formal semantic model: classes, properties, disjointness, transitivity, inverses, alignment annotations | **No.** It is validated offline against the stores and is not consulted by the live pipeline |
| **MySQL** | Structured institutional records (system of record) | Yes, for records and ReBAC verification |
| **Neo4j** | Connected institutional relationships derived from MySQL | Yes, for GraphRAG evidence and ReBAC confirmation |
| **Python policy engine** | Final authorisation authority | Yes, for every request |

Ontology reasoning is **not** integrated into the live retrieval pipeline. The project
does not claim it is.

## 2. Model

**Classes.**
- `Person`, with the disjoint subclasses `Student`, `Faculty`, `Parent`, `Administrator`, `Visitor`
- `Department`, `Course`, `Enrollment`
- `AcademicRecord`, with subclasses `Attendance`, `MarkRecord`, `FeeRecord`
- `PayrollRecord`
- `InstitutionalDocument`, with the disjoint subclasses `PublicDocument` and `FacultyOnlyDocument`
- `Permission`, `AccessPolicy` (and its subclass `RelationshipPolicy`), `AdminDuty`
  (individuals SYSTEM, HR, FINANCE, EXAM, ACADEMIC)

`Person`, `Department`, `Course`, `AcademicRecord` and `PayrollRecord` are pairwise disjoint.

**Object properties.**
- `PARENT_OF` (Parent→Student; inverse `CHILD_OF`)
- `ENROLLED_IN` (Student→Course)
- `TEACHES` (Faculty→Course; inverse `TAUGHT_BY`)
- `BELONGS_TO` (→Department)
- `OFFERED_BY` (Course→Department, functional)
- `HAS_PREREQUISITE` (Course→Course, transitive and irreflexive)
- `HAS_ATTENDANCE` (sub-property of `HAS_ACADEMIC_RECORD`)
- `HAS_PAYROLL_RECORD`, `HAS_DUTY`, `GRANTS`

**Data properties.** `studentId`, `facultyId`, `parentId`, `courseCode`, `credits`, `semester`,
`departmentId`, `attendancePercentage`, `marksObtained`, `visibility`, `effectiveDate`,
`linkStatus`, `dutyName`, `netSalary`.

## 3. Alignment with the stores

Each class and property carries alignment annotations:
- `camp:mysqlTable`: the table that stores it
- `camp:neo4jLabel`: the node label
- `camp:neo4jRelationship`: the edge type

The validator checks that every annotated table exists in the SQLAlchemy metadata and every
label or edge type is managed by `graph_sync`. It also checks that every managed edge type has
an ontology property whose domain and range match the graph's source and target labels.

| Ontology term | MySQL | Neo4j |
|---|---|---|
| Student / Faculty / Parent / Department / Course | students / faculty / parents / departments / courses | same labels |
| PARENT_OF | guardian_links (ACTIVE) | PARENT_OF |
| ENROLLED_IN | enrollments | ENROLLED_IN |
| TEACHES | teaching_assignments | TEACHES |
| BELONGS_TO | students.department_id, faculty.department_id | BELONGS_TO |
| OFFERED_BY | courses.department_id | OFFERED_BY |
| HAS_PREREQUISITE | course_prerequisites | HAS_PREREQUISITE |
| HAS_ATTENDANCE / Attendance | attendance | (not in graph: protected record) |
| PayrollRecord / HAS_PAYROLL_RECORD | payroll | (not in graph) |
| AdminDuty / HAS_DUTY | admin_duty_grants | (not in graph) |

## 4. Validation and reasoning

```powershell
.venv\Scripts\python.exe knowledge\ontology\validate_ontology.py
```

1. **Syntax.** The file parses as RDF/XML.
2. **Required terms and structure.** All required classes and properties are declared, and
   every domain, range, subclass, inverse and disjoint member is declared.
3. **Alignment** with MySQL and `graph_sync` (see above).
4. **Reasoning over instance data exported from MySQL.** Forward chaining over a subset of
   RDFS and OWL 2 RL rules: subclass closure, domain/range typing, inverses and transitivity.
   It then checks for disjointness violations, irreflexivity (prerequisite cycles) and
   functional-property violations.
5. **Example SPARQL over the inferred graph.** All prerequisites of CSE308J (transitive) give
   CSE303J and CSE302J. The inferred `CHILD_OF` of PAR_001 gives RA2611003010001. The
   instructors of CSE308J's prerequisites are a 3-hop query.

Last run: valid, with 210 TBox triples (22 classes, 13 object properties, 14 data properties).
It inferred 969 subclass types, 260 inverse edges and 1 transitive prerequisite, and found no
consistency problems. The report is written to `knowledge/ontology/validation_report.json`.
Tests: `tests/ontology/test_ontology.py` also checks that planted disjointness and cycle
violations are caught.

Full OWL DL reasoning (for example HermiT through owlready2) is not used. The rule subset
above is enough for the constraints this model declares, and adding a separate reasoner would
be an extra service with no live consumer.
