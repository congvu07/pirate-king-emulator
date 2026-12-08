// Decompiles the functions of the given C++ classes to C, one file per class.
// Ghidra only reads the program; nothing is executed.
//
// Usage (headless):
//   analyzeHeadless <projectDir> <projectName> -import <binary> -scriptPath tools/ghidra
//       -postScript ExportDecompiled.java <outDir> <Class1,Class2,...>
// @category PirateKing

import java.io.File;
import java.io.PrintWriter;
import java.util.*;

import ghidra.app.decompiler.DecompInterface;
import ghidra.app.decompiler.DecompileOptions;
import ghidra.app.decompiler.DecompileResults;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.listing.Function;
import ghidra.program.model.symbol.Namespace;

public class ExportDecompiled extends GhidraScript {
    @Override
    public void run() throws Exception {
        String[] args = getScriptArgs();
        File outDir = new File(args[0]);
        outDir.mkdirs();
        // analyzeHeadless.bat splits arguments on commas, so accept the list either way.
        // An argument starting with '+' names a free function (substring match), exported to functions.c.
        Set<String> classes = new HashSet<>();
        List<String> functions = new ArrayList<>();
        for (int i = 1; i < args.length; i++) {
            for (String a : args[i].split(",")) {
                if (a.startsWith("+")) {
                    functions.add(a.substring(1));
                } else {
                    classes.add(a);
                }
            }
        }

        DecompInterface decompiler = new DecompInterface();
        decompiler.setOptions(new DecompileOptions());
        decompiler.openProgram(currentProgram);

        Map<String, List<Function>> byClass = new TreeMap<>();
        for (Function f : currentProgram.getFunctionManager().getFunctions(true)) {
            Namespace ns = f.getParentNamespace();
            if (ns != null && classes.contains(ns.getName())) {
                byClass.computeIfAbsent(ns.getName(), k -> new ArrayList<>()).add(f);
            }
            String full = f.getName(true);
            for (String name : functions) {
                if (full.contains(name) && !f.isThunk() && !f.isExternal()) {
                    byClass.computeIfAbsent("functions", k -> new ArrayList<>()).add(f);
                    break;
                }
            }
        }
        for (Map.Entry<String, List<Function>> e : byClass.entrySet()) {
            try (PrintWriter out = new PrintWriter(new File(outDir, e.getKey() + ".c"), "UTF-8")) {
                for (Function f : e.getValue()) {
                    DecompileResults res = decompiler.decompileFunction(f, 120, monitor);
                    out.println("// ==== " + f.getName(true) + " @ " + f.getEntryPoint());
                    if (res.decompileCompleted()) {
                        out.println(res.getDecompiledFunction().getC());
                    } else {
                        out.println("// decompilation failed: " + res.getErrorMessage());
                    }
                }
            }
            println("exported " + e.getKey() + ": " + e.getValue().size() + " functions");
        }
        decompiler.dispose();
    }
}
