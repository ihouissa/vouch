# Check quantities and cost

![Warehouse quantities with sample rates and a measured subtotal](images/estimate.png)

Open **Estimate**. Select **Floor slab** to see the source parts and rate. The original example uses 90 m³ at NZD 260 per m³, which gives NZD 23,400. Check the unit before comparing items.

You can also ask in **Project chat**. “How much steel do we need?” gives 10,378.688 kg, from the frames and the base plates. Then ask “What will that cost?” for the price of the same two lines. “What is the roof area?” and “How much cladding?” work in the same way, also while you preview a change.

Use **Project rates** to review the pricing basis. Sample amounts exclude tax, margins, design and temporary works allowances. Check the scope and all unpriced work before using any subtotal.

Rates that you type stay in the browser tab until you save them or select **Clear edits**. You can close the window, or discard a preview, and continue later. **Quantity survey and rates** in the worked office works in the same way. If you open a saved estimate while you have unsaved edits, choose **Unsaved estimate** in the list to go back to them.

## How a line is priced

Vouch uses the All Hands Build price rules. It adds waste to material only. It charges labour at the wage rate and includes the machine cost separately. For each cubic metre of slab, the example uses NZD 210 for material with waste, NZD 40 for labour and NZD 10 for the machine. The drawing still measures 90 m³ even when the order includes extra material.

Vouch rounds each measured line to cents before adding the lines. It splits those cents across products by quantity. In civil comparisons, activities that use one rate share the rounded cost of that rate. A zero quantity needs a check. A blank rate in a building survey means unpriced. Enter 0 only for work that is free. The warehouse rate template still needs a complete set of rates and a source.

## Save an estimate for another app

- In the warehouse, open **Estimate** and choose **Download estimate JSON** below the table. Finish or discard any preview first.
- In the worked office, open **Project tools**, then **Quantity survey and rates**. Choose a saved estimate and select **Download estimate JSON**.

The file is an All Hands Build version 1 draft. It includes the revision and line references. The original drawings, notes and product allocations stay in Vouch. A partial estimate has no full total. Vouch checks each amount and the subtotal before it creates the file. If another app would round a line differently, keep the original workbook and review the rate.

**Keep this file internal.** It can contain costs and wages. Do not send it to a client.
