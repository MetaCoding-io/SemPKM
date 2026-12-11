<!-- GENERATED FILE. Do not edit. Source: models/personal-finance/README.md. Regenerate with: python3 scripts/sync-model-docs.py -->
> **Bundled model documentation.** This page mirrors the `README.md` shipped inside the `personal-finance` Mental Model archive. The same text is available in the app under **Admin > Models > Personal Finance > Documentation** and at `/api/models/personal-finance/docs`. To change it, edit `models/personal-finance/README.md` and run `scripts/sync-model-docs.py`.

# Personal Finance

**Model ID:** `personal-finance` · **Namespace:** `urn:sempkm:model:personal-finance:` · **Prefix:** `pf:`

The Personal Finance model brings GIST-grounded and REA/READY accounting primitives into SemPKM. It separates backward-looking economic **Transactions** (events) from forward-looking **Budgets**, **Goals**, and **Recurring Rules** (commitments), linked to **Accounts** (resources) and hierarchical **Categories**.

## Types

### Account

A balance-bearing financial account (checking, savings, credit card, investment, loan, retirement, or cash), grounded in `gist:FinancialAgreement` and aligned with `schema:BankAccount`.

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| Account Name | string | ✓ | Display name for the account |
| Account Type | enum | ✓ | `checking`, `savings`, `credit-card`, `investment`, `loan`, `retirement`, `cash` |
| Institution | string | | Bank, brokerage, or issuer name |
| Balance | decimal | | Current balance |
| Currency | enum | | `USD`, `EUR`, `GBP`, `CAD`, `JPY` |
| Interest Rate (%) | decimal | | Annual percentage rate / APY |
| Status | enum | | `active`, `dormant`, `closed` |
| Date Added | date | | When the account was added |

### Transaction

An economic exchange event (`expense`, `income`, or `transfer`), grounded in `gist:Event` and enriched with REA/EREN thematic roles (`fromAccount`, `toAccount`, `counterparty`, `paymentMethod`).

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| Description | string | ✓ | Summary of the transaction |
| Type | enum | ✓ | `expense`, `income`, `transfer` |
| Amount | decimal | ✓ | Monetary amount |
| Currency | enum | | ISO currency code |
| Date | date | ✓ | Transaction date |
| Counterparty | string | | Merchant, employer, or payee |
| Payment Method | enum | | `card`, `ach`, `wire`, `cash`, `check` |
| From Account | → Account | | Source account |
| To Account | → Account | | Destination account |
| Category | → Category | | Expense/income category |
| Fulfills Budget | → Budget | | Budget allocation fulfilled by this transaction |
| Contributes To Goal | → Goal | | Financial goal advanced by this transaction |

### Category

A hierarchical classification category for spending and income, grounded in `gist:Category`.

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| Category Name | string | ✓ | Display label |
| Kind | enum | ✓ | `expense`, `income`, `transfer`, `savings` |
| Parent Category | → Category | | Optional parent category |
| Tax Deductible | boolean | | Whether items in this category are tax deductible |

### Budget

A forward-looking spending commitment for a category and time period (READY commitment-fulfillment pattern).

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| Budget Name | string | ✓ | Name of the budget allocation |
| Period | enum | | `weekly`, `monthly`, `quarterly`, `annual` |
| Allocated Amount | decimal | ✓ | Planned spending limit |
| Actual Amount | decimal | | Actual spending recorded |
| Currency | enum | | ISO currency code |
| Status | enum | | `open`, `tracking`, `over-budget`, `closed` |
| Category | → Category | | Target category |
| Start Date | date | | Period start date |
| End Date | date | | Period end date |

### Goal

A financial target such as an emergency fund, debt payoff, or investment milestone, grounded in `gist:Goal`.

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| Goal Name | string | ✓ | Goal title |
| Goal Type | enum | | `emergency-fund`, `savings`, `debt-payoff`, `investment`, `purchase` |
| Target Amount | decimal | ✓ | Target balance |
| Current Amount | decimal | | Current saved/paid progress |
| Currency | enum | | ISO currency code |
| Target Date | date | | Desired completion date |
| Status | enum | | `planned`, `in-progress`, `achieved`, `abandoned` |
| Linked Account | → Account | | Dedicated savings/loan account |

### RecurringRule

A recurring financial commitment or expected income schedule (rent, subscriptions, payroll).

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| Rule Name | string | ✓ | Name of the recurring item |
| Type | enum | | `expense`, `income`, `transfer` |
| Frequency | enum | ✓ | `weekly`, `biweekly`, `monthly`, `quarterly`, `annual` |
| Expected Amount | decimal | ✓ | Expected recurring amount |
| Currency | enum | | ISO currency code |
| Next Due Date | date | | Next scheduled occurrence |
| Auto-Pay | boolean | | Whether automatically drafted |
| Status | enum | | `active`, `paused`, `cancelled` |
| Account | → Account | | Associated account |
| Category | → Category | | Associated category |

## Relationships

```
Transaction ──fromAccount──▸ Account
Transaction ──toAccount──▸ Account
Transaction ──hasCategory──▸ Category
Transaction ──fulfillsBudget──▸ Budget
Transaction ──contributesToGoal──▸ Goal
Budget ──forCategory──▸ Category
Goal ──linkedAccount──▸ Account
RecurringRule ──ruleAccount──▸ Account
RecurringRule ──ruleCategory──▸ Category
```

## Views and saved queries

Table views exist for every type, plus four saved queries:

| Query | Description |
|-------|-------------|
| Active Budgets | Open and tracking budgets with allocated vs actual amounts |
| Recent Expenses | Expense transactions sorted newest-first |
| Financial Goals in Progress | Active savings and debt-payoff goals |
| Cash Flow Graph | Graph linking transactions, accounts, categories, and budgets |

## Installation

Go to **Admin > Models**, pick **Personal Finance** from the bundled catalog (or enter `/app/models/personal-finance`), and click **Install**.

---

**Back:** [Chapter 11: Mental Model Catalog](11-mental-model-catalog.md)
