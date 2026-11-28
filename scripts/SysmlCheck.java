import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import net.sourceforge.plantuml.FileFormat;
import net.sourceforge.plantuml.FileFormatOption;
import net.sourceforge.plantuml.SourceStringReader;
import org.omg.sysml.interactive.SysMLInteractive;
import org.omg.sysml.interactive.VizResult;

/**
 * Validates a SysML v2 file with the OMG pilot implementation and renders views to SVG.
 * Usage: SysmlCheck <library dir> <model.sysml> [<out.svg> <view> <style[,style]> <element[,element]>]...
 */
public class SysmlCheck {
    public static void main(String[] args) throws Exception {
        SysMLInteractive sysml = SysMLInteractive.createInstance();
        // A relative path gets URL-encoded by the loader and then fails on the spaces in the library folders.
        sysml.loadLibrary(Path.of(args[0]).toAbsolutePath().toString());
        var result = sysml.process(Files.readString(Path.of(args[1])), true);
        if (result.getException() != null) {
            System.err.println(result.formatException());
            System.exit(2);
        }
        for (var issue : result.getIssues()) {
            System.out.println(issue.getSeverity() + " line " + issue.getLineNumber() + ": " + issue.getMessage());
        }
        System.out.println(args[1] + ": " + result.getSyntaxErrors().size() + " syntax errors, "
                + result.getSemanticErrors().size() + " semantic errors, " + result.getWarnings().size() + " warnings");
        if (result.hasErrors()) System.exit(1);

        for (int i = 2; i + 3 < args.length; i += 4) {
            List<String> styles = new ArrayList<>(List.of(args[i + 2].split(",")));
            styles.add("PUMLCODE"); // ask for PlantUML text instead of an image
            VizResult viz = sysml.viz(List.of(args[i + 3].split(",")), List.of(args[i + 1]), styles, List.of());
            String code = viz.getPlantUML();
            if (viz.hasException() || code == null) {
                System.err.println("render failed for " + args[i] + ": " + viz.formatException() + " " + viz.getText());
                System.exit(3);
            }
            // Smetana is PlantUML's built-in layout engine, so Graphviz does not have to be installed.
            code = code.replaceFirst("@startuml", "@startuml\n!pragma layout smetana")
                    // Element links carry fresh random IDs on every run and only work inside the Jupyter kernel.
                    .replaceAll("\\[\\[psysml:[^\\]]*\\]\\]", "");
            var svg = new java.io.ByteArrayOutputStream();
            new SourceStringReader(code).outputImage(svg, new FileFormatOption(FileFormat.SVG));
            // PlantUML reports its own failures as a picture of the error message, not as an exception.
            String text = svg.toString("UTF-8");
            if (text.contains("Cannot find Graphviz") || text.contains("Syntax Error")) {
                System.err.println("render failed for " + args[i] + ": PlantUML drew an error message");
                System.exit(3);
            }
            // The repository's hooks reject trailing whitespace and a missing final newline.
            Files.writeString(Path.of(args[i]), text.replaceAll("[ \\t]+(?=\\r?\\n)", "").stripTrailing() + "\n");
            System.out.println("wrote " + args[i]);
        }
        System.exit(0);
    }
}
