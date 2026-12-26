"""Reproducible summaries for engineering review, using the shared print path."""
from __future__ import annotations

from io import BytesIO
import json
import math
import textwrap
from zipfile import ZipFile

from .typography import BODY
from .analysis import AnalysisError
from ._analysis_loads import fingerprint


_METHODS = {
    "criterion_review": (
        "Project limits on a named calculation",
        "Verify the input plan. Repeat the calculation. Select each governing measurement.",
        "Convert compatible units before comparing each magnitude to its project limit.",
        "A blocked check has no valid comparison. Regulatory compliance is unassessed.",
    ),
    "warehouse": (
        "Transverse portal",
        "Lengths use m, pitch uses degrees and line load uses N per m of sloping roof.",
        "Elastic modulus uses Pa, area uses m^2 and inertia uses m^4.",
        "Ridge height = eaves + span tan(pitch) / 2. Roof action = line load x sloping length.",
        "Plane frame solution K u = f. Reactions = K u - f at restrained components.",
        "Use horizontal x, upward y and positive counterclockwise rotation.",
    ),
    "frame": (
        "Plane frame and truss",
        "Solve K u = f on free components. Reactions = K u - f at supports.",
        "Axial stress = tensile force / area. Frame fibre stress = N/A - M y/I.",
        "Uniform actions use actual length. No shear deformation, joint slip or second order.",
    ),
    "profile_frame": (
        "Spatial frame from physical sections",
        "Use the physical section centroids and explicit analytical joints.",
        "Rotate the elastic bending axes until the product of inertia vanishes.",
        "Use the supplied torsion constant or the selected annular polar moment.",
        "At each fibre use N/A + My z/Iy - Mz y/Iz.",
        "Check both ends and stationary stresses at material corners.",
        "For a tube search the full circumference. Outer torsion shear = torque x radius / J.",
    ),
    "space_frame": (
        "Spatial frame and truss",
        "Use global XYZ and right-hand rotations. Load vectors give [Fx,Fy,Fz,Mx,My,Mz].",
        "Member x follows start to end. The supplied reference defines the local xz plane.",
        "Principal-axis normal stress = N/A + My z/Iy - Mz y/Iz. Torsion = GJ times twist per m.",
        "Compare integrated strain energy with half the work of the final applied actions.",
    ),
    "spatial_bracing": (
        "One-way axial links in a spatial frame",
        "Positive engagement permits free travel. Negative engagement creates an initial lack of fit.",
        "For a tension link, demand = extension - engagement. Reverse the extension for compression.",
        "Axial force magnitude = EA/L times the positive part of demand.",
        "Solve the reduced force and travel equations. Rebuild with slack and neutral links removed.",
        "Compare each case separately with the bilateral source. No geometric stiffness or cable sag.",
    ),
    "spatial_thermal": (
        "Spatial temperature changes and restraint",
        "Positive changes heat the section. Gradients follow the local principal axes.",
        "Free axial strain = alpha times the change at the centroid.",
        "Free rotation gradients about y and z = alpha times (gradient z, minus gradient y).",
        "Subtract the integrated free motion before the elastic solve. Restore it at each station.",
        "Thermal work = minus half the integral of force and moment times free strain and curvature.",
        "The total work includes mechanical loads, support movements and thermal work.",
        "The material stays linear elastic. No fire assessment or heat transfer.",
    ),
    "spatial_cases": (
        "Spatial action combinations",
        "Resolve force and moment vectors in the declared global or local member axes.",
        "Move an offset force to the centreline with the couple offset cross force.",
        "Split the member at every interior point and line-load boundary. Keep the end releases.",
        "Check all six action jumps across every split and sum the global support reactions.",
        "Support displacements and spring ground positions remain the same in every combination.",
    ),
    "member_weight": (
        "Spatial member weight",
        "Member mass = length x line mass. A stated bulk density multiplies the section area.",
        "The weight acts in global negative Z. Each frame receives a uniform line action.",
        "Each axial link contributes half its weight at each end. Check the centre of mass.",
        "Compare the change in support resultants with each factored weight force and moment.",
    ),
    "warehouse_space": (
        "Coupled warehouse structure",
        "Positive X points east, Y north and Z up. Report moments about the east south base.",
        "Resolve the supplied side and roof pressures by simple spans between frames.",
        "Apply each end rectangle to four corner nodes with bilinear weights at its centroid.",
        "Divide each triangular end load equally among the two eaves and ridge.",
        "Check three forces, three moments and integrated elastic strain energy for each solution.",
    ),
    "cracked_section": (
        "Biaxial section with compression-only concrete",
        "Use one axial strain and two curvatures. The original elastic centre is the reference point.",
        "Integrate the compressed polygon and remove each active circular bar segment.",
        "Add the complete elastic steel contribution. Solve the three equilibrium equations with a damped tangent.",
        "Compare bar stress, curvature, strain bounds and balance with the original uncracked response.",
    ),
    "warehouse_cracked_sections": (
        "No-tension comparison at warehouse footing cuts",
        "Rebuild each complete pad solution. Use its signed axial force and two concurrent moments.",
        "Compute the linear axial strain field at each cut with compression-only concrete and fully elastic steel.",
        "Exclude all partial trial sets from the combined peaks. Keep the individual failure records.",
        "The comparison does not change the original support stiffness, contact region or frame reactions.",
    ),
    "warehouse_base_flexure": (
        "Flexible plates at all warehouse bases",
        "Solve all original frame and soil states. Retain the supported end forces and moments in local pad axes.",
        "Use the lower faces of the two flanges and the web to transfer the column cut actions to each plate.",
        "Resolve a gross elastic bending field with unilateral rod tension and local support pressure.",
        "Compare the concurrent tension and rigid shear with the original supplied thresholds when available.",
        "The grid comparison checks the last two changes on each plate. Review every unresolved case separately.",
    ),
    "warehouse_base_plates": (
        "Column bases and embedded anchor rods",
        "Use identical warehouse geometry for the fitted frame and the reinforced footing studies.",
        "Test symmetric rod locations against the host, all bars, the column envelope and the other anchors.",
        "Preserve the column knee openings and trim the lower ends. Test the actual hardware geometry.",
        "Transform the complete support reaction into the pad axes. Apply the opposite force at the plate underside.",
        "Solve for rigid contact pressure, rod tension and elastic shear. Positive plate normal force denotes uplift.",
        "Check each load path. A local mismatch does not update the global frame reactions or the support model.",
    ),
    "warehouse_footing_sections": (
        "Full-width footing sections and straight reinforcement",
        "Recover each contact field from its own spatial frame and solid support calculation.",
        "Integrate the ground tractions and uniform vertical loads outside each cut. Check both free bodies.",
        "Take six actions about the elastic centre. Positive axial force denotes tension.",
        "Only the bars parallel to the cut normal replace concrete in the elastic section comparison.",
        "Review all cover, bond, crack, anchorage, shear and load transfer assumptions separately.",
    ),
    "warehouse_soil_cases": (
        "Elastic footing combinations and concurrent member actions",
        "Start each declared load combination from its own undeformed support condition.",
        "Recompute the elastic frame and all solid contact areas independently for every combination.",
        "Keep the signed joint response with each governing pressure, movement or force. Retain support IDs.",
        "A blocked case suppresses all complete envelopes and member checks. Solved cases remain visible.",
        "Review mesh changes, gross member contacts, tensile patches, connection details and soil properties.",
    ),
    "warehouse_soil_refinement": (
        "Coupled footing mesh comparison",
        "Subdivide each initial pad interval. Keep the frame geometry, load patches, materials and soil inputs.",
        "Check six displacement components and the support resultants at the same physical locations.",
        "Compare contact area, pressure, gap bound and total stored energy. Report the largest ratio for each change.",
        "Require both final changes to meet every tolerance. Each grid also has a directional contact check.",
    ),
    "warehouse_soil_frame": (
        "Spatial frame on elastic solid footings",
        "Use a rectangular traction patch at every column. Retain all translations and the chosen rotations.",
        "The transpose of each force pattern measures the corresponding patch movement by virtual work.",
        "Condense the frame and the solid blocks. Keep all lower vertical coordinates on independent spring beds.",
        "Iterate the vertical compression zones. Check both integration directions and each positive final tangent.",
        "Replay every solid and the frame. Verify joint work, support reactions, movement and total energy.",
        "Review the mesh and all soil, restraint, column and anchor assumptions. No material resistance checks.",
    ),
    "warehouse_footings": (
        "Spatial frame and rigid footings",
        "Keep each column joint condition and transform the pad motion to the column base.",
        "Ground pressure = subgrade modulus x positive indentation. Zero pressure permits a gap.",
        "Clip each rectangular pad at zero pressure. Integrate the compression area and moments.",
        "Condense the elastic frame and solve the contact forces with a damped Newton iteration.",
        "Recover all frame actions. Check interface equilibrium, external balance and energy.",
        "Ground shear and torsion require independent restraint at each pad centre.",
    ),
    "roof_truss": (
        "Pin-jointed roof truss",
        "Transfer each projected roof strip to its top joint. Weight splits between end nodes.",
        "Axial action = E A x projected extension / length. Positive means tension.",
        "Check strain energy sum(N^2 L / (2 EA)) against half the final force-displacement product.",
    ),
    "braced_bays": (
        "Braced elevation",
        "Check each combination independently. A tension-only bar needs positive extension.",
        "Omit compressed unilateral braces, recheck their extensions and verify a stable active set.",
        "Storey drift ratio = horizontal displacement difference / storey height.",
    ),
    "combinations": (
        "Signed load combinations",
        "Split members at load boundaries. Sum case actions times each stated factor.",
        "Solve each elastic system separately. Envelope components can have different cases.",
    ),
    "portal_pressures": (
        "Frame actions from net surface pressure",
        "Integrate signed pressures over each longitudinal zone. Simple spans carry each strip.",
        "East reaction share = 1 - x / bay. West share = x / bay, with x local to that bay.",
        "Use outward normal for wind. Downward load uses the stated plan or sloping area.",
        "Compare forces, transverse frame moments and first moments from the east end.",
    ),
    "modal": (
        "Undamped free vibration",
        "Solve K phi = omega^2 M phi. Frequency in Hz = omega / (2 pi).",
        "Amplitudes are relative. Repeated modes can have different individual shapes.",
    ),
    "spatial_modal": (
        "Spatial free vibration",
        "Solve K phi = omega^2 M phi with unit modal mass and independent release rotations.",
        "Use consistent line mass, declared cross-section inertia and rigid equipment offsets.",
        "Project six full rigid motions before support elimination. Use the centre of mass for rotations.",
        "Participation fractions use the accessible mass. Check whole-body and constrained values separately.",
    ),
    "spatial_mode_refinement": (
        "Spatial vibration mesh comparison",
        "Extend the coarse displacement and rotation fields to each refined node.",
        "Compare the strain and inertia forms before each mass-weighted shape comparison.",
        "Use squared direction cosines of the principal angles for each selected frequency band.",
        "Check both successive changes. Use complete modal clusters for cumulative participation.",
    ),
    "spatial_buckling": (
        "Spatial flexural and sway stability",
        "Retain the signed axial force from each source segment and the two transverse gradients.",
        "Solve (K + G_preload + factor G_reference) phi = 0 for positive factors only.",
        "Normalise by the preload tangent. Check member work, spring work and modal residuals.",
        "A high factor cannot establish resistance to other forms of instability.",
    ),
    "spatial_history": (
        "Simultaneous spatial ground motion",
        "Solve M u'' + (alpha M + beta K) u' + K u = -M R ag for all free coordinates.",
        "Use piecewise linear input and Newmark average acceleration. Start from relative rest.",
        "Retain fixed and elastic support reactions, including mass and damping effects.",
        "Report simultaneous global base sums about the mass centre. Check time and mesh resolution separately.",
        "Peaks refer to samples. The calculation stops at the final supplied time.",
    ),
    "spatial_spectrum": (
        "Spatial elastic earthquake response",
        "Project full consistent inertia onto each selected ground acceleration direction.",
        "Use the supplied period and pseudo-acceleration curve. Interpolate linearly within its range.",
        "Scale each mode by participation times pseudo-acceleration divided by squared circular frequency.",
        "Combine individual signed scalar quantities. Independent component peaks are not simultaneous.",
        "Base forces include fixed and elastic support reactions. Base moments refer to the mass centre.",
    ),
    "spatial_record_spectrum": (
        "Spatial spectra from simultaneous input records",
        "Use one oscillator family per declared direction. Start from relative rest.",
        "Locate peaks within each linear acceleration segment and at its ends.",
        "Multiply the largest relative displacement by squared circular frequency for pseudo-acceleration.",
        "Include the selected model periods. Compare peaks with values at record samples.",
        "Period zero gives maximum ground acceleration magnitude. No post-record motion or hazard scaling.",
    ),
    "record_spectrum": (
        "Elastic spectrum from ground acceleration",
        "Each oscillator solves u'' + 2 zeta omega u' + omega^2 u = -ag.",
        "Use zero initial relative displacement and velocity. Interpolate input linearly.",
        "Search internal stationary points for displacement, velocity and absolute acceleration.",
        "Pseudo-acceleration = omega^2 x largest relative displacement magnitude.",
        "Period zero reports peak ground acceleration. No tail beyond the supplied record.",
    ),
    "seismic_history": (
        "Uniform base acceleration history",
        "Apply the full consistent mass M to the rigid ground translation r.",
        "Solve M a + C v + K u = -M r ag with relative displacements and velocities.",
        "Rayleigh damping. Newmark average acceleration. Linear motion between record times.",
        "Absolute acceleration = relative acceleration + r ag.",
        "Sum all support actions at each time, including support inertia and damping.",
    ),
    "seismic_spectrum": (
        "Single-axis spectrum response",
        "Mass-normalised modes. Project a rigid ground shift with the full consistent mass.",
        "Participation = phi' M r. Effective mass = participation squared.",
        "Modal coordinate = participation x pseudo-acceleration / circular frequency squared.",
        "Use m/s^2 and seconds. Read each acceleration by linear interpolation in period.",
        "Combined absolute peaks are separate estimates. Do not sum the support peaks.",
    ),
    "buckling": (
        "Linear eigenvalue buckling",
        "Use constant axial preloads and solve K phi = factor G phi.",
        "A positive multiplier describes an idealised mode. Check imperfections separately.",
    ),
    "convergence": (
        "Refinement study",
        "Relative change = absolute difference / latest first positive value.",
        "Two successive changes at or below tolerance establish the reported numerical flag.",
    ),
    "transient": (
        "Linear transient response",
        "M a + C v + K u = f(t). Rayleigh damping C = alpha M + b K.",
        "Newmark average acceleration. Repeat with a smaller time interval.",
    ),
    "nonlinear_truss": (
        "Geometric truss response",
        "N = E A (current length / initial length - 1).",
        "Update bar directions and solve increments with the current tangent stiffness.",
    ),
    "nonlinear_frame": (
        "Geometrically nonlinear frame",
        "Subtract current chord rotation from the two end rotations to obtain local bending.",
        "Axial load = EA times change in chord length divided by original length.",
        "Each trial step checks energy decrease, projected stiffness and the new tangent.",
        "Refinement compares one nodal component at the final load. Use a separate load-step check.",
    ),
    "spatial_corotational": (
        "Geometrically nonlinear spatial frame",
        "Transport each end section by a proper rotation. Resolve both ends in the current chord frame.",
        "Elastic forces and tangent stiffness come from the same element strain energy.",
        "Chord force = EA times the change in length divided by the reference length.",
        "A constant global line force works through the integral of a cubic trial centreline.",
        "Check equilibrium on displaced nodes and restrict the path to positive tangent stiffness.",
        "Load work uses the trapezoidal rule across increments. Refine both mesh and load path.",
    ),
    "warehouse_roof_refinement": (
        "Fixed roof attachment locations on nested grids",
        "Keep the frame, pressure boundaries, attached points and connector laws.",
        "Compare one vertical motion, total energy and the largest action change at any tie.",
        "Include local slip or moment change where applicable. Require two successive passes.",
    ),
    "folded_refinement": (
        "Matched shell mesh refinement",
        "Preserve every declared join, attachment location and distributed load region.",
        "Compare displacement along the named panel normal and total strain energy.",
        "Use the original probe point for all external force and moment resultants.",
        "Require two successive changes within the supplied absolute tolerances.",
    ),
    "panel_refinement": (
        "Panel mesh refinement",
        "Retain physical positions and pressure regions while inserting complete grid lines.",
        "Compare signed transverse displacement at one fixed point and stored energy.",
        "Require two successive changes within the supplied absolute tolerances.",
    ),
    "warehouse_roof": (
        "Warehouse roof and frame interaction",
        "Replace simple-span roof forces with tractions on two trial laminate panels.",
        "Retain original wall, end and specified member weight loads on the frame.",
        "Add only the explicitly selected roof weight. Keep its contribution separate.",
        "Subdivide at frame and pressure limits. Use the selected rafter connection law.",
        "Reapply the interface forces to the frame. Check total equilibrium and work.",
    ),
    "shell_frame": (
        "Coupled shell and spatial frame",
        "Share the selected components or include relative translation under an explicit spring law.",
        "Add shell and frame stiffness and loads in the common coordinates.",
        "Recover equal and opposite tie forces. Repeat the frame solve with these loads.",
        "Check common motions, interface work, full equilibrium and total stored energy.",
        "A shared node gives no evidence of connector strength or an actual detail.",
    ),
    "folded_shell": (
        "Joined laminated shell panels",
        "Match every node on the declared straight joint and assemble in world coordinates.",
        "Use edge-tied shear on each panel. Project physical rotation onto the two director tilts.",
        "Retain three physical rotations only where the joined normals differ.",
        "Compare the two end actions with the applied line, point and restraint actions.",
        "All nodal moments and rotations below use the right-hand rule in world coordinates.",
    ),
    "laminated_panel": (
        "Orthotropic flat panel",
        "Through-depth plane stress. A, B and D integrate stiffness, its first moment",
        "and its second moment about the mid-surface. B couples extension and bending.",
        "Interpolate shear at opposite edge midpoints. Apply the supplied shear model.",
        "Recover signed stresses at each layer face and element corner. Compare energy",
        "with an independent depth integral including free strains.",
    ),
    "surface": (
        "Rectangular surface model",
        "Four-node Mindlin plate with tied shear and optional membrane action.",
        "Skin stress follows the mid-plane strain plus curvature times signed depth.",
        "Element-centre stress cannot resolve local concentrations. Check mesh sensitivity.",
    ),
    "solid": (
        "Linear solid model",
        "Four-node tetrahedra. Constant small strain from shape gradients.",
        "Isotropic Hooke law. Verify mesh refinement, especially for bending.",
    ),
    "solid_box": (
        "Prismatic solid model",
        "Six linear tetrahedra per grid cell. Compute constant small strain per element.",
        "Isotropic Hooke law. Verify mesh refinement, especially for bending.",
    ),
    "quadratic_solid": (
        "Triquadratic elastic solid",
        "Use rectangular solids with 27 displacement nodes and 27 Gauss points. Stress components follow xx, yy, zz, xy, yz, zx.",
        "Strain uses engineering shear. Subtract isotropic free thermal strain before the stress calculation.",
        "Check the six resultants, free residual and stored energy against mechanical, support and thermal work.",
        "Bound convex stress and motion measures with Bernstein coefficients on each brick subdivision.",
        "Bounds apply to the calculated field. Check edge singularities and the numerical discretisation separately.",
    ),
    "foundation_contact": (
        "Elastic foundation contact",
        "Use triquadratic bricks. Retain vertical motion on the bottom face. Condense the other coordinates.",
        "For each strip, divide the quadratic gap at its real roots. Integrate pressure where the gap is negative.",
        "Apply independent tangential springs on the full base. Check the tangent, energy and six resultants.",
        "Compare both strip directions and two mesh changes separately. Review every tolerance and warning.",
    ),
    "warehouse_pad_contact": (
        "Elastic support under one warehouse footing",
        "Retain the original six column actions, other loads, body force and uniform settlement.",
        "Replace the original base pressure and shear with vertical compression and separate horizontal springs.",
        "Check equilibrium and energy. Compare with the rigid pressure field at the same column actions.",
        "The frame reactions remain fixed. Check compatibility, anchors, soil response and cracking separately.",
    ),
    "warehouse_pad_solid": (
        "Gross elastic pad volume",
        "Transfer the stage reactions at the actual eccentric column. Use an affine top patch on the gross elastic block.",
        "Clip bottom pressure to compression. Distribute the independent horizontal restraint over that same area.",
        "Use 27 displacement nodes and 27 Gauss points per brick. Remove rigid motion by volume moments.",
        "Compare the six local resultants at the column and ground. Check work, equilibrium and the fixed probe across grids.",
        "One-way elastic trial. Check the assumed anchor path, sliding, uplift, cracking and reinforcement independently.",
    ),
    "section": (
        "Elastic section",
        "Normal stress = E (N / EA + ky z - kz y) about the elastic centre.",
        "Curvature includes the product of inertia. Host material excludes embedded parts.",
    ),
    "moment_curvature": (
        "Section response at prescribed curvature",
        "Strain = e + k (dy z - dz y). Direction [dy,dz] is a unit curvature vector.",
        "Integrate each stress branch over exact rectangular or circular strips.",
        "Solve the centre strain e at fixed axial force. Tension is positive.",
        "My = integral of stress times z. Mz = integral of stress times -y.",
        "Moments refer to the initial elastic centre. Parallel and perpendicular use curvature axes.",
        "Boundary points apply limiting strains. They have no code or strength reduction factors.",
    ),
    "member_actions": (
        "Signed member action diagrams",
        "Use the local positive x cut. Axial force is positive in tension.",
        "Integrate signed linear shear between load boundaries to recover the quadratic moments.",
        "Solve pairwise intersections for changes of governing combination within each piece.",
        "Check stationary points and both sides of every boundary. Preserve concurrent actions.",
    ),
    "member_capacity": (
        "Supplied member limits",
        "Repeat the source study and verify its member basis. Axial tension is positive.",
        "Use the actions on the cut with positive local x normal. Plane force_y_N opposes shear_N.",
        "Each signed plane ratio is the sum of local actions divided by signed intercepts.",
        "Maximise each quadratic ratio at segment ends and at any interior maximum.",
        "Ratios near one need separate numerical review. Missing assignments remain blocked.",
    ),
    "portal_sizing": (
        "Grouped portal section comparison",
        "Enumerate every group assignment from the identified finite catalogue.",
        "Use each option's elastic stiffness and member weight in all selected cases.",
        "Check the signed material fibres and action interactions at simultaneous cuts.",
        "Compare declared eave and ridge movements at the nominated combinations.",
        "The frontier excludes any option with a qualifying alternative no worse on every",
        "objective and better on one. Only the selected primary member quantities count.",
    ),
    "warehouse_sizing": (
        "Warehouse section alternatives",
        "Assign a supplied physical section to each group of primary members and axial links.",
        "Regenerate the signed pressures, member weight and spatial frame response.",
        "Search signed normal stress and continuous global movements along the members.",
        "Rank only trials within the supplied limits. Keep every unresolved trial visible.",
        "The frontier covers gross mass, cost and carbon at the supplied rates.",
        "No joint, clearance, stability or code decision follows from this comparison.",
    ),
    "compare_sections": (
        "Portal section comparison",
        "Solve each option with its own EA and EI. Check endpoints and stationary stresses.",
        "Rank qualifying options by mass across all frames. A ratio above one exceeds its limit.",
    ),
    "pad_contact": (
        "Rectangular base contact",
        "Pressure = max(0, a + b x + c y). Integrate over the positive region.",
        "Match force and both moments with a Newton iteration. Offsets use the base centre.",
    ),
    "portal_contact": (
        "Frame loads at separate bases",
        "Downward force = Ry + centred weight. Offset = (M - height Rx) / downward force.",
        "Match the base action with a compressive-only plane of pressure.",
    ),
    "retaining_wall": (
        "Static retaining wall strip",
        "Rankine active pressure for level backfill. Use kN and kNm per metre of wall.",
        "Toe offset = (resisting moment - overturning moment) / net downward action.",
        "Supply uplift separately. Pressure under the one-metre strip uses Pa.",
    ),
    "bolt_group": (
        "Elastic fastener group",
        "Distribute force by relative stiffness. Add k T (-y,x) / sum(k r^2) for torsion.",
        "Nominal bearing stress = resultant / (shank diameter x plate thickness).",
    ),
    "flexible_plate": (
        "Flexible plate and unilateral support",
        "Use a rectangular Mindlin plate with tied transverse shear. Include gross flexural stiffness over the holes.",
        "Compression pressure = foundation stiffness times the positive penetration. Integrate outside the bores.",
        "Bolt tension = axial stiffness times the positive mean lift over the annular bearing area.",
        "The loading uses either an affine normal patch or the original weld tractions and bolt shear moments.",
        "Compare reactions with the rigid plate at the same load factor. Verify work and refine both grid axes.",
        "Elastic bending only. No local resistance, hole stiffness reduction, yielding, friction or issue approval.",
    ),
    "end_plate": (
        "Rigid plate and tension springs",
        "Separate along local z. Positive gap g = d + rx y - ry x, with rotations in radians.",
        "Bolt tension = k max(0,g). Pressure = c max(0,-g). Exclude the circular holes.",
        "Check the normal work against the combined bolt and contact energy.",
        "Shear acts at the same bolt points. Nominal bearing uses shank diameter and thickness.",
    ),
    "portal_knee_actions": (
        "Portal knee action transfer",
        "Cut the rafter on the outside of the plate. Resolve chord forces on the plate side.",
        "Transfer moments to the column face by adding (cut - centre) cross force.",
        "Bolt tension = k max(0,gap). Contact pressure = c max(0,-gap). Exclude holes.",
        "The shear group resists direct shear and in-plane torsion. No friction contribution.",
        "Review all three force and moment balances, including the pressure resultant.",
    ),
    "portal_knees": (
        "Repeated portal knee details",
        "Match column and rafter ends at each eave. Check both physical member axes.",
        "Plate volume = thickness x (rectangle area - sum of circular bores).",
        "Set mass includes the stated fastener hardware. Check each arrangement separately.",
    ),
    "reinforcement_cage": (
        "Parametric reinforcement cage",
        "Use the specified local axis and two cyclic transverse axes to form each link.",
        "Divide the length or width between the covered centres into equal intervals.",
        "Bend length = (inside radius + diameter / 2) x angle in radians.",
        "Review clearances using swept-disk bounds and chord errors at each bend.",
    ),
    "bent_reinforcement": (
        "Straight and bent bar paths",
        "Use signed circular turns in each specified plane with continuous tangents.",
        "Bend length = (inside radius + diameter / 2) x absolute angle in radians.",
        "Each chord distance has an error at most the sum of both arc rises.",
        "Use the lower bound for each conservative capsule gap and through-opening check.",
    ),
    "straight_reinforcement": (
        "Straight reinforcement",
        "Centres span the distribution width less one diameter and both edge covers.",
        "Bar length = host length - both end covers. Mass = density x area x length.",
        "Check every opening and every pair of bars for conservative clearance.",
    ),
    "weld_group": (
        "Elastic weld-line group",
        "Area = sum(throat x length). Stress vector = force / area + torque (-y,x) / J.",
        "J integrates squared distance over effective throat area. Check both endpoints.",
    ),
    "member_deflection": (
        "Continuous beam displacement",
        "Recover each polynomial displacement from the section actions and end translations.",
        "Check the result against the source stations and the integrated axial strain.",
        "Subtract the selected baseline case and moving reference line.",
        "Bound the maximum on each interval with the convex hull of the polynomial controls.",
        "Use each supplied reference length and the stricter of the stated movement limits.",
    ),
    "spatial_weld_group": (
        "Elastic spatial weld lines",
        "At each throat line use the tangent, in-plane transverse axis and throat normal.",
        "Movement = group translation + rotation cross offset from the area centre.",
        "Integrate the directional spring work along each straight line for six rigid motions.",
        "Resolve the endpoint tractions and verify all six resultants and strain energy.",
        "If supplied, combine the stress to limit ratios by the square root of their sum of squares.",
    ),
    "warehouse_link_clearance": (
        "Warehouse link end spaces",
        "Use oriented boxes around every product. Each end can move by a whole number of steps.",
        "Compare projections along world axes, face normals and edge cross products.",
        "Minimise the largest end cut first. Then minimise each end in the specified order.",
        "Repeat the solid overlap screen. A positive clearance leaves all link attachments unresolved.",
        "The indicated bound is conservative. It is not a connection strength prediction.",
    ),
    "warehouse_joint_assembly": (
        "Warehouse primary member cuts",
        "Rebuild the physical members and supplied knee details from the same pressure source.",
        "Drill the near flange and fit the rafter faces to the recorded end plate and ridge.",
        "Compare gross and net volume independently. Keep all axial links at full length.",
        "Group each physical overlap by the two original source products before comparison.",
        "Check every unresolved pair separately. The gross analytical model remains unchanged.",
    ),
    "portal_knee_welds": (
        "Portal rafter weld actions",
        "Match the sharp I profile with the spatial frame area and both bending inertias.",
        "Project the rafter on the plate. Check the fillet throat and bolt clearances.",
        "Apply the rafter section actions at the outer plate cut and preserve the moment arm.",
        "Use integrated directional weld springs. Check both effective throat endpoints.",
        "An interaction ratio above one exceeds the supplied component stress envelope.",
    ),
}


def _ascii(text):
    # Never allow control characters or unsupported glyphs to vanish in print.
    return json.dumps(str(text), ensure_ascii=True)[1:-1]


def _value(value):
    if value is None:
        return "unavailable"
    if type(value) is float:
        return f"{value:.10g}"
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(map(_value, value)) + "]"
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value)


def _line(row, keys=None):
    return "   ".join(f"{k} = {_value(row[k])}" for k in keys or sorted(row) if k in row)


def _simple(row):
    return {k: v for k, v in row.items() if k not in ("scope", "review_required", "solver")
            and not isinstance(v, dict) and
            (not isinstance(v, (list, tuple)) or
             (len(v) <= 6 and all(not isinstance(x, (dict, list, tuple)) for x in v)))}


def _inputs(data, prefix=""):
    """Compact scalar and vector requests into path-labelled lines."""
    for key, value in sorted(data.items()):
        name = f"{prefix}{key}"
        if isinstance(value, dict):
            if value:
                yield from _inputs(value, name + ".")
            else:
                yield f"{name} = empty map"
        elif isinstance(value, (list, tuple)) and value and (
            len(value) > 9 or any(isinstance(x, (dict, list, tuple)) for x in value)
        ):
            for i, item in enumerate(value):
                if isinstance(item, dict):
                    yield from _inputs(item, f"{name}[{i}].")
                else:
                    yield f"{name}[{i}] = {_value(item)}"
        else:
            yield f"{name} = {_value(value)}"


def _motion(data, fields=("x", "y", "rz"), *, signed=True):
    movement = data["displacements"]
    for i, label in enumerate(fields):
        unit = "rad" if label in ("rx", "ry", "rz", "beta_x", "beta_y") else "m"
        valid = [(abs(row[i]), node, row[i]) for node, row in movement.items() if row[i] is not None]
        if valid:
            _, node, value = max(valid)
            note = "signed" if signed else "magnitude"
            yield f"Largest absolute nodal {label} at {node} = {_value(value)} {unit} ({note})"


def _support_record(data):
    if "boundary" not in data:
        return
    yield "Prescribed support motion and elastic support work"
    yield "Use m and rad in the support component order. Spring reaction = S (ground - node)."
    yield "Each bilateral spring stores half the relative motion times the opposing reaction."
    yield "Support work assumes all loads and movements increase in the same proportion."
    yield _line(data, ("member_strain_energy_J", "spring_strain_energy_J",
                       "mechanical_load_work_J", "boundary_work_J"))
    yield _line(data, ("energy_balance", "energy_difference_J", "energy_roundoff_estimate_J"))
    if data["energy_balance"] == "roundoff_limited":
        yield "The work difference is too small for a reliable relative check. Inspect the absolute residual."
    for uid, record in sorted(data["boundary"].items()):
        yield uid + "   " + record["source"]
        yield "Prescribed   " + _value(record["prescribed"])
        if "spring_reaction" in record:
            yield "Ground motion   " + _value(record["ground"])
            yield "Spring reaction   " + _value(record["spring_reaction"])


def _frame(data):
    yield data["solver"] + ".  Scaled condition number = " + _value(data["scaled_condition_number"])
    yield "Support reactions [Fx N, Fy N, M Nm]"
    for name, reaction in sorted(data["reactions"].items()):
        yield f"{name}   {_value(reaction)}"
    if "boundary" in data:
        yield _line(data, ("strain_energy_J", "external_work_J", "relative_energy_residual"))
        yield from _support_record(data)
    yield from _motion(data)
    yield "Equilibrium    " + _line(data["equilibrium"])
    yield "Sampled extreme actions by magnitude. Signs use member-local axes."
    for field in ("axial_N", "shear_N", "moment_Nm", "stress_plus_Pa", "stress_minus_Pa"):
        values = ((abs(s[field]), key, s["x_m"], s[field]) for key, element in data["members"].items()
                  for s in element["stations"] if field in s)
        best = max(values, default=None)
        if best:
            _, key, x, value = best
            yield f"{field} = {_value(value)}   {key}   distance from start = {_value(x)} m"


def _pad(data):
    if data.get("status") == "blocked":
        yield "Contact blocked. " + data["reason"]
        return
    yield _line(data, ("contact", "contact_area_m2", "contact_fraction"))
    yield _line(data, ("min_pressure_Pa", "max_pressure_Pa", "criterion_ratio"))
    yield _line(data, ("iterations", "normalized_equilibrium_error"))
    yield "Pressure plane   " + _line(data["pressure_coefficients"])


def _results(operation, data):
    if operation == "criterion_review":
        yield _line(data["plan"], ("operation", "study_revision", "study_source"))
        yield "Plan SHA-256   " + data["plan"]["plan_sha256"]
        yield "Calculation result SHA-256   " + data["result_sha256"]
        yield _line(data["counts"])
        yield from data["calculation_warnings"]
        if data["calculation_scope"]:
            yield data["calculation_scope"]
        for pin, check in sorted(data["checks"].items()):
            yield "Project criterion   " + _line(check["rule"], ("id", "version", "metric"))
            yield "Digest   " + pin
            yield "Limit   " + _line(check["rule"], ("operator", "limit", "unit"))
            if check["status"] == "blocked":
                yield "Blocked   " + check["reason"]
            else:
                yield "Measurement   " + _line(check["observation"], ("case", "object_id", "value", "unit"))
                yield "Outcome   " + check["status"]
    elif operation == "warehouse":
        yield "Portal status = " + data["status"]
        for missing in data["missing"]:
            yield "Missing input   " + missing
        yield from data["issues"]
        basis = data["standards"]
        yield "Design basis record = " + basis["status"] + ". Regulatory compliance unassessed."
        if basis["missing"]:
            yield "Missing basis fields   " + ", ".join(basis["missing"])
        yield from basis["issues"]
        yield "Wind blocked. " + data["wind"]["reason"]
        if data["status"] == "calculated":
            yield "Portal count = " + str(data["geometry"]["frame_count"])
            for k, v in sorted(data["summary"].items()):
                yield f"{k} = {_value(v)}"
            yield from _frame(data["results"])
    elif operation == "frame":
        yield from _frame(data)
    elif operation in ("space_frame", "profile_frame", "spatial_thermal", "spatial_bracing"):
        if operation=="spatial_bracing":
            yield from data["warnings"]
            yield _line(data["basis"],("operation","revision","combination","basis_sha256"))
            yield _line(data["checks"]["state_counts"])
            yield _line(data["checks"],("pivots","singular_faces","max_complementarity_product_J",
                                        "max_consistency_residual_N"))
            yield data["energy_identity"]
            yield _line(data,("max_link_strain","mechanical_load_work_J","engagement_term_J","energy_balance"))
            for uid,group in sorted(data["groups"].items()):
                yield uid+"   "+_line(group,("response","engagement_m","source"))
            for uid,link in sorted(data["links"].items()):
                yield uid+"   "+_line(link,("group","state","extension_m","unused_travel_m","axial_N",
                                            "bilateral_axial_N","change_N","force_tolerance_N"))
        if operation=="spatial_thermal":
            yield from data["warnings"]
            yield _line(data["basis"],("operation","revision","combination","basis_sha256"))
            yield _line(data,("mechanical_load_work_J","thermal_work_J","energy_balance","energy_difference_J"))
            for key,group in data["groups"].items():
                yield key+"   "+_line(group,("thermal_expansion_per_C","source"))
                for zone in group["zones"]:
                    yield "Zone   "+_line(zone)
            for uid,values in data["change_from_mechanical"]["reactions"].items():
                yield uid+"   Change in support actions   "+_value(values)
        if operation == "profile_frame":
            yield from data["warnings"]
            yield "Basis SHA-256   " + data["basis"]["basis_sha256"]
            yield "Selected mass (kg)   " + _value(data["basis"]["total_mass_kg"])
            for item in data["basis"]["physical_contacts"].get("issues",[]):
                yield "Physical review   " + _line(item, ("elements", "kind", "depth_m"))
            for uid, info in data["basis"]["profiles"].items():
                yield uid + "   " + _line(info, ("length_m", "mass_kg", "principal_rotation_deg"))
                yield "Section   " + _line(info["properties"], ("area_m2", "centroid_yz_m"))
                yield "Stiffness data   " + _line(data["basis"]["members"][uid],
                                                  ("inertia_y", "inertia_z", "torsion_constant"))
                for key in ("minimum", "maximum"):
                    yield key + "   " + _line(data["normal_extrema"][uid][key],
                                             ("fibre", "x_m", "normal_Pa", "declared_ratio"))
                if "annulus" in info:
                    yield "Tube   " + _line(data["normal_extrema"][uid],("twist_rad","outer_torsion_shear_Pa"))
                    for key in ("minimum","maximum"):
                        yield key + "   " + _line(data["normal_extrema"][uid][key],
                                                 ("principal_yz_m","angle_from_local_y_deg","search_gap_Pa"))
        yield _line(data, ("strain_energy_J", "external_work_J", "relative_energy_residual",
                           "scaled_condition_number"))
        yield "Support reactions [Fx N, Fy N, Fz N, Mx Nm, My Nm, Mz Nm]"
        for uid, force in sorted(data["reactions"].items()):
            yield uid + "   " + _value(force)
        yield from _support_record(data)
        yield from _motion(data, ("x", "y", "z", "rx", "ry", "rz"))
        yield "Equilibrium   " + _line(data["equilibrium"])
        if "shear_strain_energy_J" in data:
            yield "Timoshenko members. Shear strain = transverse force / (G x supplied effective area)."
            yield "Centreline slope includes shear strain. Section rotation excludes it."
            yield "Transverse shear energy (J)   " + _value(data["shear_strain_energy_J"])
        yield "Absolute sampled member extrema. Use JSON for signed station values."
        for uid, member in sorted(data["members"].items()):
            rows = member["stations"]
            peak = {"axial_N": max(abs(r["axial_N"]) for r in rows)}
            if operation=="spatial_thermal":
                yield uid+"   "+_line(member["thermal"],("parent","range","group","change_C","gradient_local_yz_C_m"))
                peak["total_axial_strain"]=max(abs(r["total_axial_strain"]) for r in rows)
                peak["elastic_axial_strain"]=max(abs(r["axial_strain"]) for r in rows)
            if member["kind"] == "frame":
                if "shear" in member:
                    yield uid + "   " + _line(member["shear"])
                    peak["resultant_shear_strain"] = max(math.hypot(*r["shear_strain_local_yz"]) for r in rows)
                peak["torsion_Nm"] = abs(rows[0]["moment_local_Nm"][0])
                peak["bending_Nm"] = max(math.hypot(*r["moment_local_Nm"][1:]) for r in rows)
                if "normal_stress_Pa" in rows[0]:
                    peak["fibre_Pa"] = max(abs(x) for r in rows for x in r["normal_stress_Pa"].values())
            yield uid + "   " + _line(peak)
    elif operation in ("roof_truss", "braced_bays"):
        yield _line(data, ("total_mass_kg", "total_length_m", "layout"))
        for name, case in sorted(data["cases"].items()):
            yield "Case   " + name
            yield _line(case["summary"], ("strain_energy_J", "external_work_J"))
            for metric in ("axial_min_N", "axial_max_N", "horizontal_m", "vertical_m"):
                yield metric + "   " + _line(case["summary"][metric])
            for brace, state in sorted(case["brace_states"].items()):
                yield brace + "   " + _line(state)
            if "storey_drift" in case:
                uid, value = max(case["storey_drift"].items(), key=lambda v: abs(v[1]["signed_ratio"]))
                yield f"Largest absolute drift at upper node {uid}   " + _line(value)
            yield "Equilibrium   " + _line(case["results"]["equilibrium"])
    elif operation == "combinations":
        for key, item in sorted(data["combinations"].items()):
            yield f"Combination {key}   " + _line(item["factors"])
            yield from _frame(item["results"])
    elif operation == "portal_pressures":
        yield "Basis SHA-256   " + data["basis"]["basis_sha256"]
        yield "Frame count = " + str(len(data["frames"]))
        for metric, record in sorted(data["extremes"].items()):
            for bound in ("min", "max"):
                yield f"{metric}   {bound}   " + _line(record[bound])
        for case, row in sorted(data["actions"].items()):
            yield f"Case {case}   " + _line(row["applied"])
        for key, row in sorted(data["balance"].items()):
            yield f"Combination {key}    reactions   " + _line(row["reaction"])
            yield "Equilibrium residuals   " + _line(row["residual"])
    elif operation == "member_actions":
        yield data["sign_convention"]
        yield "Basis SHA-256   " + data["basis_sha256"]
        yield "Source result SHA-256   " + data["result_sha256"]
        yield "Selected cases   " + ", ".join(data["selected_cases"])
        if data["omitted_cases"]:
            yield "Excluded cases   " + ", ".join(data["omitted_cases"])
        yield from data["warnings"]
        for uid,member in data["members"].items():
            yield "Member   " + uid + "   " + _line(member,("kind","length_m","start","end","segment_count"))
            for key,peak in member["resultants"].items():
                yield "Concurrent resultant   " + key + "   " + _line(peak,("value","upper","x_m","side","case"))
                yield "Concurrent actions   " + _line(peak["concurrent"])
            for key,diagram in member["diagrams"].items():
                yield key + "    envelope intervals = " + str(len(diagram["envelope"]))
                for label in ("minimum","maximum"):
                    row = diagram[label]
                    yield label + "   " + _line(row,("value","x_m","side","case","segment","slack"))
                    yield "Concurrent actions   " + _line(row["concurrent"])
    elif operation == "spatial_cases":
        basis = data["basis"]
        yield "Basis SHA-256   " + basis["basis_sha256"]
        yield "Original input SHA-256   " + basis["study_sha256"]
        yield from data["warnings"]
        yield "Reference point (m)   " + _value(basis["origin_m"])
        for key, row in sorted(data["actions"].items()):
            yield "Case   " + key + "   " + row["category"] + "   " + _line(row["applied"])
            yield "Transfer residual   " + _line(row["transfer_residual"])
        for key, row in sorted(data["combinations"].items()):
            yield "Combination   " + key + "   " + _line(row["factors"])
            yield "Replay request SHA-256   " + row["standalone_sha256"]
            yield "Equilibrium residuals   " + _line(row["balance"])
            yield _line(row["results"], ("strain_energy_J", "shear_strain_energy_J",
                                         "external_work_J", "relative_energy_residual", "scaled_condition_number"))
            for node, reaction in sorted(row["results"]["reactions"].items()):
                yield "Reaction   " + node + "   " + _value(reaction)
            for tag, cut in sorted(row["interfaces"].items()):
                yield "Internal point   " + tag + "   " + _line(cut, ("member","fraction","applied_N_Nm"))
                yield "Left and right global cuts   " + _line(cut, ("left_N_Nm","right_N_Nm"))
    elif operation == "member_weight":
        basis = data["basis"]
        yield "Basis SHA-256   " + basis["basis_sha256"]
        yield "Loaded request SHA-256   " + data["loaded_input_sha256"]
        yield "Loaded result SHA-256   " + data["loaded_result_sha256"]
        yield _line(basis, ("total_mass_kg", "total_weight_N", "gravity_m_s2", "centroid_m", "origin_m"))
        yield "Unfactored action   " + _line(basis["spatial_applied"])
        yield "Transfer residual   " + _line(basis["transfer_residual"])
        yield from data["warnings"]
        for key, row in sorted(data["changes"].items()):
            yield "Combination   " + key + "   " + _line(row, ("factor", "vertical_reaction_change_N"))
            yield "Peak vertical change   " + _line(row["maximum_nodal_vertical_change"])
            yield "Equilibrium residual   " + _line(row["balance"])
        for uid, row in sorted(basis["members"].items()):
            yield uid + "   " + _line(row, ("group", "kind", "length_m", "mass_kg_m", "mass_kg", "weight_N"))
    elif operation == "warehouse_space":
        basis = data["basis"]
        yield "Basis SHA-256   " + basis["basis_sha256"]
        yield "Physical source SHA-256   " + basis["source_sha256"]
        yield f"Frames = {len(data['frames'])}. Analytical ties and diagonals = {len(basis['brace_links'])}."
        yield f"Nodes including cuts = {len(data['nodes'])}. Origin in m = {_value(basis['origin_m'])}."
        if "physical" in basis:
            physical=basis["physical"]
            yield from physical["warnings"]
            yield "Gross model SHA-256   "+physical["detail_sha256"]
            yield _line(physical,("original_line_mass_kg_m","original_primary_mass_kg","primary_mass_kg",
                                  "primary_mass_change_kg","brace_mass_kg","total_mass_kg","total_volume_m3"))
            for key,group in physical["groups"].items():
                yield "Group   "+key+"   "+_line(group,("kind","material","length_m","mass_kg_m","mass_kg"))
                yield "Section   "+_line(group["section_profile"])
            for key,record in data["normal_extrema"].items():
                yield key+"   "+_line(record["absolute_peak"],("normal_Pa","fibre","case","x_m"))
        for key, panel in basis["end_panels"].items():
            yield key + "   " + _line(panel, ("frame", "area_m2", "centroid_yz_m", "normal_x"))
        for key, row in sorted(data["actions"].items()):
            yield "Case   " + key + "   " + _line(row["spatial_applied"])
            if "member_weight" in row:
                yield "Member weight   " + _line(row["member_weight"], (
                    "gravity_m_s2", "total_mass_kg", "total_weight_N", "centroid_m", "truss_transfer"))
        for key, row in sorted(data["balance"].items()):
            yield "Combination   " + key + "   reactions   " + _line(row["reaction"])
            yield "Equilibrium residuals   " + _line(row["residual"])
            yield _line(data["combinations"][key]["results"], (
                "strain_energy_J", "external_work_J", "relative_energy_residual", "scaled_condition_number"))
        for metric, record in sorted(data["extremes"].items()):
            for bound in ("min", "max"):
                yield f"{metric}   {bound}   " + _line(record[bound])
    elif operation=="cracked_section":
        yield from data["warnings"]
        yield "Source   "+_line(data["basis"],("study_sha256","settings_sha256","revision","bar_count","strain_bound"))
        yield "State   "+_line(data,("state","within_strain_bound","greatest_absolute_strain","condition_scaled"))
        yield "Balance   "+_line(data,("applied_N_Nm","recovered_N_Nm","residual_N_Nm","relative_residual"))
        yield "Elastic centre response   "+_line(data,("uncracked_strain_curvature","strain_curvature","stored_energy_J_m"))
        yield "Comparison   "+_line(data["comparison"],("uncracked_bar_max_id","uncracked_bar_max_Pa",
                                        "uncracked_bar_min_id","uncracked_bar_min_Pa","curvature_change_per_m"))
        yield "Concrete   "+_line(data["compression"],("net_area_m2","net_fraction","action_N_Nm","minimum_Pa","maximum_Pa"))
        yield "Steel   "+_line(data,("minimum_bar","minimum_bar_Pa","maximum_bar","maximum_bar_Pa"))
        for item in data["history"]:
            yield "Update   "+_line(item)
        for uid,bar in data["bars"].items():
            yield uid+"   "+_line(bar)
    elif operation=="warehouse_cracked_sections":
        yield from data["warnings"]
        yield "Basis   "+_line(data["basis"],("revision","site","total_cut_cases","bar_count","strain_bound",
                                             "basis_sha256","study_sha256","section_basis_sha256"))
        yield "State   "+_line(data,("status","solved","maximum_updates","maximum_relative_residual"))
        yield "Concrete states   "+_line(data["states"])
        for name,row in data["peaks"].items():
            yield name+"   "+_line(row,("value","case","support","cut","bar_id","applied_N_Nm"))
        for entry in data["outside_strain_bound"][:8]:
            yield "Outside strain bound   "+_line(entry)
        for entry in data["blocked"][:8]:
            yield "Blocked   "+_line(entry)
        for case,row in data["combinations"].items():
            for uid,cuts in row["sections"].items():
                for name,entry in cuts.items():
                    yield case+"   "+uid+"   "+name+"   "+_line(entry,("status","state","greatest_absolute_strain",
                                            "net_compression_fraction","minimum_concrete_Pa","minimum_bar_Pa","maximum_bar_Pa"))
    elif operation=="warehouse_base_flexure":
        yield from data["warnings"]
        yield "State   "+_line(data,("status","limits_supplied","over_limits"))
        yield "Basis   "+_line(data["basis"],("revision","site","case_support_pairs","grids","total_cell_cases",
                           "contact_boundary","action_factor","basis_sha256","base_basis_sha256","model_sha256"))
        for name,row in data["peaks"].items():
            yield name+"   "+_line(row,("value","plate_id","bolt","combination","support","grid_checked"))
        for case,rows in data["combinations"].items():
            for key,row in rows.items():
                yield case+"   "+key+"   "+_line(row,("status","reason","plate_id","pressure_upper_Pa","peak_abs_w_m",
                                     "peak_bending_Pa","grid_checked","request_sha256"))
                if row["status"]=="calculated":
                    for uid,rod in row["bolts"].items():
                        yield uid+"   "+_line(rod,("rigid_tension_N","tension_N","shear_N","interaction_ratio"))
    elif operation=="warehouse_base_plates":
        b=data["basis"]
        yield from data["warnings"]
        yield "Basis   "+_line(b,("basis_sha256","revision","site","frame_sha256","foundation_sha256","space_sha256"))
        yield "Trial   "+_line(data,("status","model_sha256","over_limits"))
        if b["blocked"]:
            yield "No feasible layout   "+", ".join(b["blocked"])
        for key,row in b["layouts"].items():
            yield key+"   "+_line(row,("plate_id","footing_id","checked","feasible","offsets_m","margin_m"))
        for event in data.get("unresolved",[])[:12]:
            yield "Physical conflict   "+_line(event)
        if data["status"]=="calculated":
            yield "Quantities   "+_line(data["totals"])
            for name,row in data["peaks"].items():
                yield name+"   "+_line(row)
            for uid,row in data["brace_trims"].items():
                yield uid+"   "+_line(row,("side","additional_m","retained_fraction","vertical_gap_m","connection_status"))
            for case,rows in data["combinations"].items():
                for key,entry in rows.items():
                    yield case+"   "+key+"   "+_line(b["actions"][case][key],("underside_N_Nm","column_cut_N_Nm"))
                    yield _line(entry["normal"],("mode","compression_N","max_pressure_Pa","total_tension_N","contact_fraction"))
                    for uid,item in entry["bolts"].items():
                        yield uid+"   "+_line(item,("tension_N","shear_N","nominal_hole_bearing_Pa","interaction_ratio"))
    elif operation=="warehouse_footing_sections":
        yield data["sign_convention"]
        yield from data["warnings"]
        b=data["basis"]
        yield "Basis   "+_line(b,("basis_sha256","revision","site","study_sha256","layout_sha256","support_count",
                                  "total_cut_cases","bar_count","bar_length_m","steel_mass_kg","detail_sha256"))
        yield "Largest equilibrium or integration discrepancies   "+_line(data["maximum_error"])
        yield "State   "+data["status"]+". The CSV contains all solved cuts if every state passed."
        for case,row in data["combinations"].items():
            yield case+"   "+_line(row,("status","reason","factors","tension_patches","integration_warnings"))
        for issue in data["outside_tolerances"][:8]:
            yield "Outside tolerance   "+_line(issue)
        for name,row in data["peaks"].items():
            yield name+"   "+_line(row,("value","case","footing_id","bar_id","cut","action_N_Nm"))
        for key,host in b["supports"].items():
            yield key+"   "+_line(host,("id","type","bar_count","steel_mass_kg","bar_length_m","stock_checked"))
            for label,row in host["schedule"].items():
                yield label+"   "+_line(row,("direction","face","bar_count","diameter_m","spacing_m","cut_length_m","minimum_cover_m"))
            for name,item in host["sections"].items():
                yield name+"   "+_line(item,("coordinate_m","offset_m","parallel_bars","minimum_outboard_m","world_centre_m"))
        for case,row in data["combinations"].items():
            yield case+"   "+_line(row,("status","reason","request_sha256","result_sha256"))
            if row["status"]!="calculated":
                continue
            yield "Factors   "+_line(row["factors"])
            yield "Cut actions in N and Nm. Force X Y Z followed by moment X Y Z. Stress in Pa."
            for key,cuts in row["sections"].items():
                for name,item in cuts.items():
                    yield key+"   "+name+"   "+_line(item,("action_N_Nm","outboard_contact_m2","bar_min_Pa","bar_max_Pa",
                                                          "host_min_Pa","host_max_Pa","outside_tolerances"))
    elif operation=="warehouse_soil_cases":
        yield from data["warnings"]
        yield "Basis   "+_line(data["basis"],("basis_sha256","revision","site","study_sha256","settings_sha256",
                                                "total_bricks","support_count","frame_member_count"))
        if "support_contacts" in data:
            yield "Physical model SHA-256   "+data["detail_sha256"]
            yield "Gross overlap pairs   "+str(len(data["physical_contacts"]["issues"]))
            for contact in data["support_contacts"]:
                yield "Footing conflict   "+_line(contact,("id","elements","depth_m","focus_m"))
        for case,row in data["combinations"].items():
            yield case+"   "+_line(row,("status","reason","request_sha256","result_sha256"))
            if row["status"]!="calculated":
                continue
            yield "Factors   "+_line(row["factors"])
            yield "System work   "+_line(row["work"])
            yield "Residual   "+_line(row["balance"]["residual"])
            yield "Linear range observations   "+_line(row["linear_range_observations"])
            yield "Partial contact or uncertain   "+_value(row["partial_or_uncertain"])
            for uid,item in sorted(row["footings"].items()):
                yield uid+"   "+_line(item["contact"],("region","contact_area_m2","pressure_upper_Pa","opening_upper_m"))
                yield "Concurrent column actions   "+_value(item["column_reaction_N_Nm"])
        if data["blocked"]:
            yield "No combined envelope. Resolve "+", ".join(data["blocked"])+"."
        for name,peak in data["support_envelope"].items():
            yield "Governing "+name+"   "+_line(peak)
        for metric,record in sorted(data["extremes"].items()):
            for bound in ("min","max"):
                yield f"{metric}   {bound}   "+_line(record[bound])
        for uid,item in sorted(data.get("normal_extrema",{}).items()):
            yield uid+"   peak normal stress   "+_line(item["absolute_peak"])
    elif operation=="warehouse_soil_refinement":
        yield from data["warnings"]
        yield _line(data,("combination","revision","support_count","two_successive_changes_within_tolerance",
                          "all_directional_checks_within_limits","selected_checks_within_limits"))
        for row in data["series"]:
            yield "Grid   "+_line(row,("grid_factor","bricks","solid_nodes","retained_vertical","total_energy_J",
                                        "relative_contact_residual","integration_warnings"))
            yield "Request SHA-256   "+row["request_sha256"]
            yield "Basis SHA-256   "+row["basis_sha256"]
            for key,values in row["changes"].items():
                yield key+"   "+_line(values)
    elif operation=="warehouse_soil_frame":
        b=data["basis"]
        yield from data["warnings"]
        yield "Basis   "+_line(b,("basis_sha256","revision","site","combination","source"))
        yield "Earlier footing request   "+b["study_sha256"]
        yield "Settings   "+b["settings_sha256"]
        yield "Frame without imposed motion   "+b["frame_sha256"]
        yield "Factors   "+_line(b["factors"])
        yield "Model   "+_line(b,("frame_nodes","frame_members","support_count","total_bricks","total_solid_nodes",
                                  "grid_factor","retained_vertical","coupled_coordinates"))
        yield "Prior limits   "+_line(b["linear_range"])
        yield "Current motions   "+_line(data["linear_range_observations"])
        yield "Coupled residual   "+_value(data["relative_contact_residual"])
        yield "Frame, ground and pad energy   "+_line(data["work"])
        for group,row in data["balance"].items():
            yield group+" about the frame origin   "+_line(row)
        for row in data["contact_history"]:
            yield "Coupled iteration   "+_line(row)
        for key,row in data["peaks"].items():
            yield "Governing "+key+"   "+_line(row)
        for key,row in data["footings"].items():
            info=b["pads"][key]
            yield key+"   "+_line(info,("type","cells","nodes","coupled","column_centre_m","column_patch_m"))
            yield "Independent replay digest   "+row["replay_sha256"]
            yield "Patch ground   "+_line(info["input"]["ground"],("normal_N_m3","tangential_N_m3","ground_motion_m"))
            yield "Column   "+_line(row,("column_reaction_N_Nm","column_change_N_Nm","column_movement_m_rad",
                                        "patch_movement_m_rad","peak_top_tension_Pa"))
            yield "Contact   "+_line(row["contact"],("region","normal_force_N","contact_area_m2","contact_fraction",
                                                       "pressure_upper_Pa","opening_upper_m"))
            yield "Motion and work checks   "+_line(row,("coupled_error_m_rad","base_error_m","joint_work_error_J",
                                                           "frame_reaction_error_N_Nm","support_residual"))
            yield "Solid tension bound   "+_line(row["peaks"]["tension_Pa"])
    elif operation == "warehouse_footings":
        yield "Basis SHA-256   " + data["basis"]["basis_sha256"]
        yield "Spatial analysis SHA-256   " + data["basis"]["source_sha256"]
        yield "Unfactored pad weight in N = " + _value(data["basis"]["total_unfactored_weight_N"])
        yield from data["warnings"]
        for name,row in sorted(data["combinations"].items()):
            yield "Combination   " + name + "   " + row["status"]
            if "linear_range_observations" in row:
                yield "Linear model observations   " + _line(row["linear_range_observations"])
                yield "Supplied range   " + _line(row["linear_range"])
            if row["status"] == "blocked":
                continue
            yield _line(row, ("peak_pressure_Pa", "minimum_contact_fraction", "max_abs_settlement_m"))
            yield "Residuals   " + _line(row["balance"]["residual"])
            yield _line(row, ("soil_strain_energy_J","total_strain_energy_J","total_external_work_J",
                              "relative_energy_residual"))
            for uid,pad in row["footings"].items():
                yield uid + "   " + _line(pad, ("contact","contact_fraction","centre_settlement_m",
                                                 "max_pressure_Pa","criterion_ratio"))
                yield "Ground F and M in N and Nm   " + _value(pad["ground_resultant"])
    elif operation == "spatial_history":
        yield from data["warnings"]
        yield "Action basis SHA-256   "+data["basis"]["basis_sha256"]
        yield "Record SHA-256   "+data["record_sha256"]
        yield "Source   "+data["record_source"]
        yield _line(data["basis"]["context"])
        yield "Damping   "+_line(data["damping"])
        yield _line(data,("two_successive_changes_within_tolerance",))
        for key,row in data["basis"]["directions"].items():
            yield "Direction   "+key+"   "+_line(row,("direction","total_mass_kg","accessible_mass_kg"))
        for row in data["refinement"]:
            yield _line(row,("subdivisions","count","maximum_interval_s","max_relative_residual"))
            yield _line(row,("max_force_error_N","max_moment_error_Nm","max_energy_error_J"))
            yield _line(row,("input_work_J","dissipation_J","final_energy_J"))
            if row["comparison"]:
                yield "Changes within limits   "+_value(row["comparison"]["within_limits"])
        for key,record in data["channels"].items():
            yield key+"   "+record["quantity"]+"   "+_line(record["peak"])
            if data["refinement"][-1]["comparison"]:
                yield "Last change   "+_line(data["refinement"][-1]["comparison"]["channels"][key])
        yield "Retained samples   "+", ".join(data["snapshots"])
    elif operation == "spatial_spectrum":
        yield from data["warnings"]
        if "record_sha256" in data:
            yield "Record SHA-256   "+data["record_sha256"]
        yield "Action basis SHA-256   "+data["basis"]["basis_sha256"]
        yield _line(data["basis"]["context"])
        yield _line(data,("combination","directional_combination","mass_targets_reached"))
        for key,row in data["directions"].items():
            yield "Excitation   "+key+"   "+_line(row,("direction","source","damping_ratio","spectrum_sha256"))
            yield _line(row,("total_mass_kg","included_mass_kg","mass_fraction","min_mass_fraction","target_reached"))
            yield _line(row["absolute_peaks"],("base_along_input_N","base_components_N_Nm"))
            for name,probe in row["absolute_peaks"]["probes"].items():
                yield "Probe   "+name+"   "+_line(probe)
            for mode in row["modes"]:
                yield _line(mode,("rank","period_s","pseudo_acceleration_m_s2","effective_mass_kg","base_along_input_N"))
        if data["combined_peaks"]:
            yield "Directional SRSS of separate global components"
            yield _line(data["combined_peaks"],("base_components_N_Nm",))
            for name,probe in data["combined_peaks"]["probes"].items():
                yield "Probe   "+name+"   "+_line(probe)
    elif operation == "spatial_buckling":
        yield from data["warnings"]
        yield "Signed action basis SHA-256   "+data["basis_sha256"]
        yield _line(data,("divisions","requested_modes","source_cases","omitted_cases"))
        for name,row in data["results"].items():
            yield name+"   "+row["status"]
            yield _line(row["path"],("source","preload","reference","shared_sources"))
            for mode in row["modes"]:
                yield _line(mode,("rank","critical_factor","relative_residual"))
                yield "   Combined source factors   "+_line(mode["source_factors"])
            if "refinement" in row:
                for mesh in row["refinement"]["series"]:
                    yield _line(mesh,("divisions","nodes","status","factors"))
                    if mesh["comparison"]:
                        yield _line(_simple(mesh["comparison"]))
    elif operation == "spatial_mode_refinement":
        yield from data["warnings"]
        yield _line(_simple(data))
        for level in data["series"]:
            yield _line(level,("divisions","nodes","free_coordinates","mode_count","basis_sha256"))
            yield "First frequency in Hz   "+_value(level["frequencies_Hz"][0])
            for axis,target in level["targets"].items():
                yield axis+" mass participation   "+_line(target)
            test = level["comparison"]
            if test:
                yield "Mesh energy residual   "+_line(test["projection_residual"])
                for key,group in test["groups"].items():
                    yield key+"   "+_line(group,("ranks","relative_frequency_changes","minimum_assurance",
                                                 "best_ranks","best_assurance","possible_rank_change","within_limits"))
    elif operation == "spatial_modal":
        basis = data["basis"]
        yield from data["warnings"]
        yield "Basis SHA-256   " + basis["basis_sha256"]
        yield "Mass source   " + basis["source"]
        yield _line(basis, ("total_mass_kg","centroid_m","rotary","divisions","free_coordinates",
                            "release_coordinates"))
        yield "Vector order   X, Y, Z, RX, RY, RZ. Mass in kg and inertia in kg m2."
        for key in ("whole_body","accessible","support_constrained"):
            matrix = basis["rigid_mass"][key]
            yield key.replace("_"," ").title()+"   "+_value([row[i] for i,row in enumerate(matrix)])
        yield "Included fractions of accessible mass   " + _value(data["accessible_fraction"])
        yield "Mass orthogonality residual   " + _value(data["mass_orthogonality_residual"])
        for row in data["modes"]:
            yield _line(row,("rank","cluster","frequency_Hz","period_s","relative_residual"))
            yield "   Participation   " + _value(row["participation"])
            yield "   Effective mass   " + _value(row["effective_mass"])
        for row in data["clusters"]:
            if len(row["ranks"])>1:
                yield "Repeated modes   " + _line(row,("ranks","accessible_fraction"))
    elif operation in ("modal", "buckling"):
        yield _line(_simple(data))
        for row in data["modes"]:
            yield _line(_simple(row))
    elif operation == "spatial_record_spectrum":
        yield from data["warnings"]
        yield _line(data["basis"]["context"])
        yield "Record SHA-256   "+data["record_sha256"]
        yield "Source   "+data["record_source"]
        yield "Spectra SHA-256   "+data["spectra_sha256"]
        yield "Selected modal periods   "+_value(data["modal_periods_s"])
        for axis,item in data["directions"].items():
            yield "Axis   "+axis+"   "+_line(item)
            for row in data["results"][axis]:
                yield _line(row,("period_s","pseudo_acceleration_m_s2","absolute_acceleration_m_s2",
                                  "relative_velocity_m_s","relative_displacement_m"))
    elif operation == "record_spectrum":
        yield from data["warnings"]
        yield "Spectrum SHA-256   " + data["spectrum_sha256"]
        yield "Record SHA-256   " + data["record_sha256"]
        yield "Damping ratio = " + _value(data["spectrum"]["damping_ratio"])
        yield "Period samples = " + str(len(data["results"]))
        for key in ("pseudo_acceleration_m_s2", "absolute_acceleration_m_s2",
                    "relative_velocity_m_s", "relative_displacement_m"):
            row = max(data["results"], key=lambda x: x[key])
            yield "Largest   " + _line(row, ("period_s", key))
        for row in data["results"]:
            yield _line(row, ("period_s", "pseudo_acceleration_m_s2", "absolute_acceleration_m_s2",
                              "relative_velocity_m_s", "relative_displacement_m"))
    elif operation == "seismic_history":
        yield from data["warnings"]
        yield _line(_simple(data["basis"]))
        yield "Record SHA-256   " + data["record_sha256"]
        yield "Probe   " + _line(data["probe"])
        for name, peak in data["peaks"].items():
            yield name + "   " + _line(peak)
        yield "Two successive time refinements within tolerance = " + _value(
            data["two_successive_changes_within_tolerance"])
        for row in data["refinement"]:
            yield _line(_simple(row))
            if row["peak_change"]:
                yield "Common time change   " + _line(row["common_time_max_change"])
                yield "Peak change   " + _line(row["peak_change"])
        yield "Final state   " + _line(_simple(data["samples"][-1]))
    elif operation == "seismic_spectrum":
        yield from data["warnings"]
        yield _line(_simple(data["basis"]))
        yield _line(data, ("combination", "resolved_mass_kg", "mass_fraction",
                           "unresolved_modal_mass_kg", "meets_declared_mass_target"))
        peaks = data["absolute_peaks"]
        yield "Combined base action   " + _line(peaks, ("base_reaction_N",))
        yield from _motion(peaks, signed=False)
        for row in data["modes"]:
            yield "Mode   " + _line(row, ("rank", "period_s", "pseudo_acceleration_m_s2",
                                        "effective_mass_kg", "mass_fraction", "base_reaction_N"))
    elif operation == "convergence":
        yield _line(_simple(data))
        for item in data["series"]:
            yield _line(item)
    elif operation=="spatial_corotational":
        yield from data["warnings"]
        yield _line(data["basis"],("operation","revision","combination","basis_sha256"))
        yield _line(data,("divisions","line_load_mode","zero_state_stiffness_error"))
        yield "Solution limits   "+_line(data["limits"])
        for row in data["steps"]:
            yield _line(row,("increment","load_factor","iterations","halvings","relative_residual"))
            yield _line(row,("strain_energy_J","accumulated_work_J","work_difference_J","potential_J"))
            yield _line(row,("scaled_tangent_condition_number","max_abs_axial_strain","max_relative_rotation_rad"))
        if "refinement" in data:
            ref=data["refinement"]
            yield "Absolute limits   "+_line(ref["absolute_tolerances"])
            for level in ref["series"]:
                yield _line(level,("nodes","elements","increments","max_work_gap_J","within_limits"))
                if level["changes"]:
                    yield "Changes   "+_line(level["changes"])
            yield "Two successive changes within tolerance = "+_value(ref["two_successive_changes_within_tolerance"])
        final=data["steps"][-1]
        yield "At the final load"
        yield "Balance   "+_line(final["equilibrium"])
        yield from _motion(final,("x","y","z"))
        yield _line(data["comparison_to_linear"],("largest_change_node","largest_change_m"))
        for name,row in final["single_axis_rotations"].items():
            yield "One-axis rotation   "+name+"   "+_line(row)
        yield "Reactions [Fx, Fy, Fz, Mx, My, Mz] in N and Nm"
        for name,row in final["reactions"].items():
            yield name+"   "+_value(row)
        for name,row in final["members"].items():
            yield name+"   "+_line(row,("axial_N","chord_extension_m","axial_strain","strain_energy_J"))
    elif operation in ("transient", "nonlinear_truss", "nonlinear_frame"):
        steps = data.get("steps", data.get("samples"))
        yield f"Samples = {len(steps)}. Maximum relative residual = " + _value(
            max(step["relative_residual"] for step in steps))
        yield "Last state   " + _line(_simple(steps[-1]))
        yield from _motion(steps[-1])
        best = max((math.hypot(*u[:2]), i, node) for i, step in enumerate(steps)
                   for node, u in step["displacements"].items())
        yield f"Peak nodal translation at sample {best[1]+1} on {best[2]} = {_value(best[0])} m"
        if operation == "nonlinear_frame":
            yield "Final equilibrium   " + _line(steps[-1]["equilibrium"])
            refinement = data["refinement"]
            if refinement is None:
                yield "No mesh refinement comparison. Verify subdivision sensitivity."
            else:
                yield "Refinement   " + _line(refinement["probe"], ("node", "component"))
                yield "Probe unit   " + refinement["unit"]
                for sample in refinement["series"]:
                    yield _line(sample)
                yield ("Two latest changes within tolerance = "
                       + _value(refinement["two_successive_changes_within_tolerance"]))
            yield "Final reactions [Fx N, Fy N, M Nm]"
            for name, reaction in sorted(steps[-1]["reactions"].items()):
                yield name + "   " + _value(reaction)
    elif operation in ("panel_refinement","folded_refinement","warehouse_roof_refinement"):
        yield "Source SHA-256   " + data["source_sha256"]
        yield "Two successive changes within tolerance = " + _value(
            data["two_successive_changes_within_tolerance"])
        for row in data["series"]:
            yield _line(row, ("nodes","cells","node","point_m","net_area_m2","pressure_resultant_N"))
            if operation=="warehouse_roof_refinement":
                yield _line(row,("divisions","frame_nodes","ties","external_resultant_N_Nm"))
                yield _line(row,("tie_force_N","slip_m","tie_moment_Nm","governing_change_nodes"))
                if "strip_solver" in row:
                    yield "Strip solve   "+_line(row["strip_solver"],("columns","free_dofs","scaled_condition_upper_bound"))
            if operation=="folded_refinement":
                yield _line(row, ("normal","external_resultant_N_Nm"))
            yield _line(row, ("deflection_m","strain_energy_J","within_tolerance"))
            if row["absolute_changes"] is not None:
                yield "Absolute change   " + _line(row["absolute_changes"])
    elif operation=="warehouse_roof":
        basis=data["roof_basis"]
        yield "Warehouse roof SHA-256   "+basis["basis_sha256"]
        yield "Source warehouse SHA-256   "+basis["source_sha256"]
        yield "Coupled model SHA-256   "+data["coupled_sha256"]
        yield "Combination   "+data["combination"]
        yield _line(basis,("project_id","source_revision","cells","shell_nodes","frame_nodes"))
        yield _line(basis,("net_area_m2","total_mass_kg","weight"))
        for name,case in basis["zone_ledger"].items():
            for tag,row in case.items():
                yield name+"/"+tag+"   "+_line(row,("sheet","area_m2","centroid_m","traction_Pa"))
        for key,row in data["transfer"].items():
            if not isinstance(row,dict) or key.endswith("residual"):
                yield key+"   "+_value(row)
        for name,loads in data["transfer"]["frame_resultants_N_Nm"].items():
            yield name+"   Roof forces and moments   "+_value(loads)
            yield "Ridge   "+_line(data["frame_translations"][name+"/ridge"])
        for uid,record in data.get("normal_extrema",{}).items():
            yield uid+"   Profile   "+_line(record["absolute_peak"],("x_m","normal_Pa","fibre"))
        yield from data["warnings"][2+len(data["shell"]["warnings"]):]
        yield from _results("shell_frame",data)
    elif operation=="shell_frame":
        yield from data["warnings"][:2]
        yield "Coupled basis SHA-256   "+data["basis"]["basis_sha256"]
        yield "Frame replay SHA-256   "+data["replay_sha256"]
        if "strip_solver" in data:
            yield _line(data,("free_dofs","replay_error_m_rad"))
        else:
            yield _line(data,("free_dofs","scaled_condition_number","replay_error_m_rad"))
        yield "Reaction transfer   "+_line(data["peak_tie_force"])
        if "peak_slip" in data:
            yield "Relative displacement   "+_line(data["peak_slip"])
            yield _line(data,("spring_strain_energy_J",))
        yield _line(data,("strain_energy_J","frame_applied_work_J","shell_applied_work_J"))
        yield _line(data,("frame_interface_work_J","interface_work_residual_J","work_balance_error_J"))
        yield "Global equilibrium   "+_line(data["equilibrium"])
        for label,tie in data["links"].items():
            yield label+" to "+tie["node"]+"   Frame action N and Nm   "+_value(tie["frame_action_N_Nm"])
            if "slip_m" in tie:
                yield _line(tie,("slip_m","local_frame_action_N","spring_strain_energy_J"))
        yield "Response of the linked shell"
        yield from _results("folded_shell",data["shell"])
        yield "Response of the linked frame"
        yield from _results("space_frame",data["frame"])
    elif operation=="folded_shell":
        yield from data["warnings"]
        yield "Shell basis SHA-256   "+data["basis"]["basis_sha256"]
        yield _line(data["basis"],("net_area_m2","total_mass_kg","edge_tolerance_m"))
        yield f"Nodes = {len(data['nodes'])}. Elements = {len(data['elements'])}."
        yield "Peak transverse movement   "+_line(data["peak_transverse"])
        yield "Peak global movement   "+_line(data["peak_translation"])
        for key,peak in data["peaks"].items():
            yield key+"   "+_line(peak)
        for key,panel in sorted(data["basis"]["panels"].items()):
            yield key+"   "+_line(panel,("source","total_thickness_m","mass_kg_m2","net_area_m2","axes"))
            for layer,record in panel["interfaces"].items():
                yield "Layer   "+layer+"   "+_line(record)
        for key,item in data["interfaces"].items():
            yield "Edge   "+key+"   "+_line(data["basis"]["joins"][key],("first","second","normal_angle_deg","length_m"))
            yield _line(item,("origin_m","max_joint_residual","joint_resultant_N_Nm","reaction_resultant_N_Nm"))
            for panel,values in item["panel_resultants_N_Nm"].items():
                yield "Panel action N and Nm   "+panel+"   "+_value(values)
        yield "Equilibrium   "+_line(data["equilibrium"])
        if "strip_solver" in data:
            yield _line(data,("free_dofs","max_free_residual","strain_energy_J","work_balance_error_J"))
            yield data["strip_solver"]["method"]
            yield _line(data["strip_solver"],("direction","columns","free_dofs","retained_dofs","max_column_dofs"))
            yield _line(data["strip_solver"],("scaled_infinity_norm","scaled_inverse_trace","scaled_condition_upper_bound"))
        else:
            yield _line(data,("free_dofs","max_free_residual","scaled_condition_number","strain_energy_J","work_balance_error_J"))
        for key,values in sorted(data["reactions"].items()):
            yield "Reaction N and Nm   "+key+"   "+_value(values)
    elif operation == "laminated_panel":
        yield from data["warnings"]
        yield "Panel basis SHA-256   " + data["basis"]["basis_sha256"]
        yield _line(data["basis"], ("net_area_m2", "total_thickness_m", "mass_kg_m2", "total_mass_kg"))
        yield f"Nodes = {len(data['nodes'])}. Elements = {len(data['elements'])}."
        yield "Peak transverse movement   " + _line(data["peak_transverse"])
        for key,row in data["peaks"].items():
            yield key + "   " + _line(row)
        yield "Equilibrium   " + _line(data["equilibrium"])
        yield _line(data, ("max_free_residual", "scaled_condition_number", "strain_energy_J", "work_balance_error_J"))
        for key,info in data["basis"]["interfaces"].items():
            yield "Layer   " + key + "   " + _line(info)
    elif operation in ("quadratic_solid","warehouse_pad_solid","foundation_contact","warehouse_pad_contact"):
        yield from data["warnings"]
        yield _line(data,("cells","node_count","element_count","volume_m3","bound_subdivisions"))
        yield "Material   "+_line(data["material"])
        yield "Motion stops   "+_line(data["motion_limits"])
        if data["thermal"]:
            yield "Temperature   "+_line(data["thermal"])
        if operation in ("foundation_contact","warehouse_pad_contact"):
            if operation=="warehouse_pad_contact":
                basis=data["basis"]
                yield "Basis   "+_line(basis,("basis_sha256","revision","site","rigid_contact","rigid_contact_area_m2",
                                             "rigid_pressure_peak_Pa","peak_top_tension_Pa"))
                yield "Transfer   "+_line(basis["selection"])
                yield "Footing   "+_line(basis["physical"],("id","size","origin","axes"))
                yield "Comparison with rigid support   "+_line(data["comparison"])
            ground=data["ground"]
            yield "Ground   "+_line(ground,("source","model","normal_N_m3","tangential_N_m3","ground_motion_m",
                                            "max_penetration_m","slices"))
            yield "Directional tolerances   "+_line(ground["absolute_tolerances"])
            contact=data["contact"]
            yield "Ground pressure and gap   "+_line({k:v for k,v in contact.items() if k not in ("integration","surface")})
            integ=contact["integration"]
            yield "Directional integration   "+_line(integ,("slices","check_slices","within_limits"))
            for check in integ["checks"]:
                yield "Direction "+check["outer_axis"]+" changes   "+_line(check["changes"])
            for row in data["contact_history"]:
                yield "Contact iteration   "+_line(row)
            yield "System work   "+_line(data["system_work"])
        if operation=="warehouse_pad_solid":
            basis=data["basis"]
            yield "Basis   "+_line(basis,("basis_sha256","revision","site","contact","contact_fraction",
                                         "contact_area_m2","peak_top_tension_Pa"))
            yield "Transfer   "+_line(basis["selection"])
            yield "Footing   "+_line(basis["physical"],("id","size","origin","axes"))
            for key,record in data["transfer"].items():
                yield key+"   "+_line(record)
        yield "Solver   "+_line(data["solver"])
        yield "Body force and moment   "+_value(data["loads"]["body_resultant_N_Nm"])
        for key,row in data["loads"]["tractions"].items():
            yield key+"   "+_line(row)
        yield "Equilibrium   "+_line(data["equilibrium"])
        yield "Work   "+_line(data["work"])
        for key,row in data["peaks"].items():
            yield key+"   "+_line(row)
        review=data["refinement"]
        yield "Both final comparisons within tolerance   "+_value(review["two_successive_changes_within_tolerance"])
        if review["absolute_tolerances"]:
            yield "Probe and energy tolerances   "+_line(review["absolute_tolerances"])
        for row in review["series"]:
            yield "Grid   "+_line(row,("factor","cells","free_dofs","strain_energy_J","von_mises_upper_Pa","motion_upper_m","contact_area_m2","pressure_upper_Pa","integration_within_limits","within_limits"))
            if row["probe"]:
                yield "Probe   "+_line(row["probe"])
            if row["changes"]:
                yield "Absolute changes   "+_line(row["changes"])
    elif operation in ("solid", "solid_box", "surface"):
        yield f"Nodes = {len(data['nodes'])}. Elements = {len(data['elements'])}."
        yield from _motion(data, data["fields"])
        yield "Equilibrium   " + _line(data["equilibrium"])
        yield _line(data, ("max_free_residual", "scaled_condition_number", "strain_energy_J", "volume_m3"))
        peak, key, field = max((value, name, field) for name, row in data["elements"].items()
                               for field, value in row.items() if field.startswith("von_mises_"))
        yield f"Highest cell value   {key}   {field} = {_value(peak)}"
    elif operation == "section":
        yield _line(_simple(data))
        yield from _inputs(data["properties"])
        for name, row in sorted(data["stress"].items()):
            yield name + "   " + _line(row)
    elif operation == "moment_curvature":
        yield _line(data, ("status", "direction_yz", "axial_N", "max_kinematic_curvature_per_m"))
        yield "Elastic centre [y,z] m    " + _value(data["properties"]["elastic_centroid_yz_m"])
        yield from data["warnings"]
        for i, row in enumerate(data["samples"], 1):
            yield f"Sample {i}   " + _line(row, ("curvature_per_m", "status"))
            if row["status"] == "blocked":
                yield row["reason"]
                continue
            yield _line(row, ("strain_at_elastic_centre", "force_residual_N", "zero_strain_coordinate_m"))
            yield _line(row, ("moment_parallel_Nm", "moment_perpendicular_Nm",
                              "tangent_EI_Nm2", "secant_EI_Nm2"))
        yield "The separate strain-domain chart uses " + str(len(data["strain_boundary"])) + " curvature values."
    elif operation == "member_capacity":
        basis = data["basis"]
        yield "Source study   " + _line(basis, ("operation", "revision", "source"))
        yield "Source result SHA-256   " + basis["result_sha256"]
        yield basis["source_scope"]
        yield "Member counts   " + _line(data["counts"])
        yield from data["warnings"]
        if data["governing"]:
            peak = data["governing"]
            yield "Governing   " + _line(peak, ("member", "domain", "case", "ratio", "x_m", "criterion"))
            yield "Coincident actions   " + _line(peak["actions"])
            yield "Signed intercepts   " + _line(peak["signed_intercepts"])
        for name, record in sorted(data["domains"].items()):
            yield "Domain   " + name + "   " + _line(record, ("revision", "kind", "signed_planes", "source"))
            yield record["scope"]
        for member, row in sorted(data["members"].items()):
            if row["status"] == "blocked":
                yield member + "   Blocked   " + row["reason"]
            else:
                yield member + "   " + _line(row, ("status", "domain")) + "   " + _line(
                    row["governing"], ("case", "criterion", "ratio", "x_m"))
    elif operation in ("portal_sizing","warehouse_sizing"):
        yield from data["warnings"]
        yield "Basis SHA-256   " + data["basis"]["basis_sha256"]
        yield "Source pressure SHA-256   " + data["basis"]["source_sha256"]
        yield _line(data, ("complete_enumeration", "eligible_count", "currency", "carbon_scope"))
        yield "Frame combinations   " + str(data["basis"]["frame_combinations"])
        yield "Lowest values by measure   " + _line(data["minimum_by_objective"])
        yield "Frontier   " + ", ".join(data["pareto_candidates"])
        for uid, row in sorted(data["candidates"].items()):
            yield uid + "   " + _line(data["basis"]["candidate_models"][uid]["groups"])
            if row["status"] == "unresolved":
                yield "Unresolved   " + row["reason"]
                continue
            yield _line(row, ("mass_kg", "cost", "carbon_kgCO2e", "within_declared_limits"))
            yield "Controlling check   " + _line(row["governing"])
            if operation=="warehouse_sizing":
                yield _line(row,("mass_change_kg","weight_N","physical_contacts","away_from_joints"))
                yield "Loaded study SHA-256   "+data["basis"]["candidate_models"][uid]["loaded_study_sha256"]
                for group,quantity in row["quantities"].items():
                    yield "Group   "+group+"   "+_line(quantity)
                    yield "Normal stress   "+_line(row["normal"][group])
                for case,checks in row["checks"].items():
                    for key,check in checks.items():
                        yield case+"   "+key+"   "+_line(check)
    elif operation == "compare_sections":
        yield _line(_simple(data))
        for name, row in sorted(data["options"].items()):
            yield "Option " + name + "   " + _line(row, ("frame_total_kg", "ridge_m",
                                                          "displacement_ratio", "within_declared_limits"))
            yield "Governing stress   " + _line(row["governing_stress"])
    elif operation == "pad_contact":
        yield from _pad(data)
    elif operation == "portal_contact":
        yield _line(data["portal"])
        for name, row in sorted(data["bases"].items()):
            yield name + "   " + _line(_simple(row))
            yield from _pad(row["bearing"])
    elif operation == "retaining_wall":
        yield _line(_simple(data))
        yield _line(data["lateral"], ("active_coefficient", "total_horizontal_kN_m", "overturning_kNm_m"))
        yield from _pad(data["bearing"])
    elif operation == "member_deflection":
        yield "Basis SHA-256   " + data["basis"]["basis_sha256"]
        yield "Source   " + _line(data["basis"],("source","revision","operation","maximum_recovery_error_m"))
        yield from data["warnings"]
        for name,check in sorted(data["checks"].items()):
            yield name + "   " + _line(check,("reference","direction","length_m","reference_length_m","source"))
            if check["limits"]:
                yield "Project limits   " + _line(check["limits"])
            for key,row in sorted(check["responses"].items()):
                yield key + "   " + _line(row,("case","minus","peak_m","upper_m","span_fraction",
                                                "limit_m","criterion_ratio","status"))
                yield "Peak   " + _line(row["absolute_peak"],("member","segment","x_m","value_m","search_gap_m"))
    elif operation in ("bolt_group", "weld_group", "spatial_weld_group"):
        yield _line(_simple(data))
        for name, row in sorted(data.get("bolts", data.get("welds")).items()):
            yield name + "   " + _line(_simple(row))
            for endpoint in row.get("ends", []):
                yield "End   " + _line(endpoint)
    elif operation=="warehouse_link_clearance":
        yield "Basis SHA-256   "+data["basis"]["basis_sha256"]
        yield "Status   "+data["status"]
        yield from data["warnings"]
        yield _line(data["basis"],("numerical_allowance_m","target_m","candidate_pairs"))
        if data["status"]=="calculated":
            yield "Model SHA-256   "+data["model_sha256"]
            yield "Projected bound   "+_line(data["projected_minimum"])
            yield "Totals   "+_line(data["totals"])
            yield "Final solid conflicts   "+str(len(data["solid_check"]["issues"]))
            for uid,row in sorted(data["links"].items()):
                yield uid+"   "+_line(_simple(row))
                for end in ("start","end"):
                    yield end+"   "+_line(row,(end+"_joint_m",end+"_cut_m"))
        else:
            for issue in data["proof"]["blockers"]:
                yield "Unresolved pair   "+_line(issue)
    elif operation=="warehouse_joint_assembly":
        yield "Basis SHA-256   "+data["basis"]["basis_sha256"]
        yield "Model SHA-256   "+data["model_sha256"]
        yield from data["warnings"]
        yield _line(data["totals"])
        for step in ("before","after"):
            current=data["contact"][step]
            yield "Contacts "+step+"   "+_line(current,("source_pairs","candidates","part_checks"))
            yield "Source pairs   "+_line(current["source_counts"])
        for metric,record in sorted(data["source_weld_peaks"].items()):
            yield "Source weld   "+metric+"   "+_line(record)
        for uid,item in sorted(data["members"].items()):
            yield uid+"   "+_line(_simple(item))
            yield "Net volumes   "+_line(item["part_net_m3"])
        for item in data["contact"]["after"]["issues"]:
            yield item["id"]+"   "+"   ".join(item["elements"])+"   "+_line(item,("kind","depth_m"))
    elif operation == "portal_knee_welds":
        yield "Basis SHA-256   " + data["basis"]["basis_sha256"]
        yield "Weld metal   " + _line(data["basis"]["totals"])
        yield "Rafter   " + _line(data["basis"]["section"])
        yield from data["warnings"]
        for metric,peak in data["peaks"].items():
            yield "Peak   " + metric + "   " + _line(peak)
        for uid,joint in sorted(data["basis"]["joints"].items()):
            yield uid + "   " + _line(joint,("min_plate_edge_m","min_hardware_gap_m","bolt","nearest_feature"))
            if "column_fit" in joint:
                yield "Column flange and web   "+_line(joint["column_fit"])
            for case,row in sorted(data["responses"][uid].items()):
                yield case + "   " + _line(row,("strain_energy_J","external_work_J","equilibrium_residual"))
                for metric,peak in row["peaks"].items():
                    yield metric + "   " + _line(peak)
    elif operation=="flexible_plate":
        basis=data["basis"]
        yield from data["warnings"]
        yield _line(basis,("operation","revision","basis_sha256"))
        yield "Application   "+_line(basis["application"])
        yield "Original actions   "+_line(basis["unscaled_action"])
        yield "Scaled actions   "+_line(basis["action"])
        yield "Plate   "+_line(basis["plate"])
        yield "Material   "+_line(data["material"])
        yield "Motion stops   "+_line(data["motion_limits"])
        yield "Motion   "+_line(data["response"])
        yield "Bending   "+_line(data["plate"])
        yield "Contact   "+_line(data["contact"])
        yield "Integration   "+_line(data["quadrature"])
        yield "Transferred actions   "+_line(data["load_projection"])
        if "contact_boundary" in data:
            for step in data["refinement"]["series"]:
                curve=step["contact_boundary"]
                yield "Contact boundary   "+_line(step,("cells",))+"   "+_line(curve,("method","partial_cells","active_area_m2","fixed_sample_area_m2"))
                yield "Direction check   "+_line(curve["directional_difference"])
                yield "Fixed sample difference   "+_line(curve["fixed_sample_difference"])
        yield "Global balance   "+_line(data["equilibrium"])
        yield "Energies   "+_line(data,("strain_energy_J","bolt_energy_J","contact_energy_J",
                                       "half_applied_work_J","relative_energy_error"))
        yield "Solver   "+_line(data["solver"])
        yield "Counters   "+_line(data,("cells","relative_residual","all_spring_fallbacks"))
        for uid,row in sorted(data["bolts"].items()):
            yield "Bolt   "+uid+"   "+_line(row)
        review=data["refinement"]
        yield "Both final comparisons within tolerance   "+_value(review["two_successive_changes_within_tolerance"])
        if review["absolute_tolerances"]:
            yield "Absolute tolerances   "+_line(review["absolute_tolerances"])
        for row in review["series"]:
            yield "Grid   "+_line(row,("cells","coordinates","iterations","peak_abs_w_m","peak_bolt_tension_N",
                                        "pressure_upper_Pa","contact_area_m2","strain_energy_J",
                                        "peak_bending_Pa","within_limits"))
    elif operation == "end_plate":
        yield "Plate summary   " + _line(_simple(data))
        yield "Normal equilibrium   " + _line(_simple(data["normal"]))
        for uid, record in sorted(data["bolts"].items()):
            yield "Bolt   " + uid + "   " + _line(record)
    elif operation == "portal_knee_actions":
        yield "Source   " + _line(data["basis"], ("project_id","revision","source"))
        yield "Source result SHA-256   " + data["basis"]["result_sha256"]
        yield "Joint and case pairs   " + _line(data["counts"])
        yield from data["warnings"]
        for key, record in sorted(data["peaks"].items()):
            yield key + "   " + _line(record)
        for uid, cases in sorted(data["responses"].items()):
            joint=data["basis"]["joints"][uid]
            if "column_fit" in joint:
                yield "Column flange and web   "+uid+"   "+_line(joint["column_fit"])
            for case, row in sorted(cases.items()):
                if row["status"] == "blocked":
                    yield f"{uid}   {case}   Blocked   " + row["reason"]
                else:
                    yield f"{uid}   {case}   " + _line(row["normal"], ("mode","compression_N","max_pressure_Pa"))
                    yield "Peak bolt tension, N   " + _line(row["peaks"]["tension_N"])
    elif operation == "portal_knees":
        yield f"Resolved knees = {len(data['joints'])}. Distinct details = {len(data['templates'])}."
        yield _line(data["totals"])
        for name, row in sorted(data["joints"].items()):
            yield name + "   " + _line(row, ("locked", "column", "rafter", "net_edge_min_m"))
            yield "Detail   " + row["detail_sha256"]
    elif operation in ("straight_reinforcement", "bent_reinforcement", "reinforcement_cage"):
        yield _line(data, ("host_id", "plane", "axis", "status", "total_bars", "total_m", "total_kg"))
        if data["counts"]:
            yield "Geometry conflicts    " + _line(data["counts"])
        if data["overlength_layers"]:
            yield "Stock length exceeded. A verified splice or other supply plan is missing."
            yield "Affected layers    " + ", ".join(data["overlength_layers"])
        if not data["stock_checked"]:
            yield "No stock length comparison is available."
        for label, name in (("Closest bar pair", "minimum_bar_gap"),
                            ("Closest opening", "minimum_opening_cover"),
                            ("Least self-clearance", "minimum_self_gap"),
                            ("Clearance search", "clearance_search")):
            if data.get(name) is not None:
                yield label + "   " + _line(data[name])
        for key, row in sorted(data["schedule"].items()):
            yield "Layer   " + key
            yield _line(_simple(row))
            for bend in row.get("bends", []):
                yield "Bend   " + _line(bend)
        if data["conflicts_omitted"]:
            yield "Only the first 128 conflicts appear. Review all affected bar identifiers."
        for conflict in data["conflicts"]:
            yield _line(conflict)
    else:
        raise AnalysisError("No calculation report for this operation")


def _bounded(rows):
    """Keep the shared report within print margins, even for long adversarial labels."""
    from reportlab.pdfbase.pdfmetrics import stringWidth

    lines = []
    for row in rows:
        text = _ascii(row)
        if len(text) > 8192:
            text = text[:8192] + " [suffix omitted. See JSON.]"
        for line in textwrap.wrap(text, 82):
            if len(lines) >= 125:
                return lines + ["Further lines omitted from print. Review the complete JSON record."]
            if stringWidth(line, BODY, 10) > 500:
                lines.extend(textwrap.wrap(line, 46))
            else:
                lines.append(line)
    return lines


def study_report(request, report, output):
    """Build the existing technical report. PDF carries exact canonical study records."""
    from .reports import report_files

    if report.get("input_sha256") != fingerprint(request):
        raise AnalysisError("Report source changed")
    operation, result = report["operation"], report["result"]
    if operation not in _METHODS or output not in ("pdf", "docx"):
        raise AnalysisError("No calculation report for this operation")
    title, *formulas = _METHODS[operation]
    context = [
        "Unissued study. A qualified engineer must verify all safety-critical work.",
        "Input SHA-256   " + report["input_sha256"],
        "Output SHA-256   " + fingerprint(report),
        "Units are SI unless a field specifies otherwise. Angles use degrees or labelled radians.",
        "Missing values and unsupported checks cannot establish acceptance.",
        "The print summary rounds results. JSON records preserve the calculation precision.",
        ("See attached study.json and results.json. The attachments contain the complete request and result."
         if output == "pdf" else
         "Editable copy. Keep the study and results JSON files with this draft."),
        "Revision   " + report["revision"],
        "Study source   " + report["source"],
    ]
    if result.get("scope"):
        formulas.append(result["scope"])
    if result.get("solver"):
        formulas.append(result["solver"])
    sections = [
        (title, _bounded(context)),
        ("Calculation method and scope", _bounded(formulas)),
        ("Result summary", _bounded(_results(operation, result))),
        ("Submitted inputs", _bounded(_inputs(request["input"]))),
        ("Review record", [
            "Check geometry, material and section data, support assumptions and load sources.",
            "Check applicable rules, all cases and the numerical accuracy against an independent solution.",
            "Review references   12-engineering-analysis.md and 13-standards-engine.md.",
            "A software test cannot authorise construction, fabrication or issue.",
        ]),
    ]
    raw = report_files(sections)["report." + output]
    if output == "docx":
        # DOCX contains generated ZIP member dates. Normalise archive metadata,
        # keeping the submitted revision and any source dates inside the content.
        stream = BytesIO()
        with ZipFile(BytesIO(raw)) as source, ZipFile(stream, "w") as dest:
            for entry in source.infolist():
                payload = source.read(entry)
                entry.date_time = (1980, 1, 1, 0, 0, 0)
                dest.writestr(entry, payload)
        return stream.getvalue()
    from pypdf import PdfReader, PdfWriter
    from ._analysis_views import appendix

    writer = PdfWriter(clone_from=BytesIO(raw))
    writer.pdf_header = max(writer.pdf_header, "%PDF-1.4")  # EmbeddedFiles name tree
    sheets = appendix(request, report)
    if sheets:
        writer.append_pages_from_reader(PdfReader(BytesIO(sheets)))
    for name, item in (("study.json", request), ("results.json", report)):
        data = json.dumps(item, allow_nan=False, sort_keys=True, separators=(",", ":")).encode()
        writer.add_attachment(name, data)
    stream = BytesIO()
    writer.write(stream)
    return stream.getvalue()
