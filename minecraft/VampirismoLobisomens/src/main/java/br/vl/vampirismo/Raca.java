package br.vl.vampirismo;

import org.bukkit.Material;

/** Cada raça é uma scoreboard tag no jogador (funciona com /tag, como no addon). */
public enum Raca {
    HUMANO("humano", "Humano", "amuleto_humano", "§eAmuleto Humano", Material.EMERALD),
    CVAMPIRO("cvampiro", "Caçador de Vampiros", "insignia_cvampiro", "§6Insígnia de Caçador de Vampiros", Material.GOLD_NUGGET),
    CLOBISOMEM("clobisomem", "Caçador de Lobisomem", "insignia_clobisomem", "§7Insígnia de Caçador de Lobisomem", Material.IRON_NUGGET),
    VAMPIRO("vampiro", "Vampiro", "amuleto_vampiro", "§4Amuleto de Vampiro", Material.FERMENTED_SPIDER_EYE),
    LOBISOMEM("lobisomem", "Lobisomem", "amuleto_lobisomem", "§8Amuleto de Lobisomem", Material.BONE),
    BRUXO("bruxo", "Bruxo", "amuleto_bruxo", "§5Amuleto de Bruxo", Material.AMETHYST_SHARD),
    HIBRIDO("hibrido", "Híbrido (Vampiro-Lobisomem)", "amuleto_hibrido", "§cAmuleto Híbrido", Material.ECHO_SHARD),
    ANJO("anjo", "Anjo", "amuleto_anjo", "§bAmuleto de Anjo", Material.FEATHER),
    DEMONIO("demonio", "Demônio", "amuleto_demonio", "§4Amuleto de Demônio", Material.BLAZE_POWDER);

    public final String tag;
    public final String nome;
    public final String itemId;
    public final String nomeItem;
    public final Material base;

    Raca(String tag, String nome, String itemId, String nomeItem, Material base) {
        this.tag = tag;
        this.nome = nome;
        this.itemId = itemId;
        this.nomeItem = nomeItem;
        this.base = base;
    }

    public static Raca porTag(String tag) {
        for (Raca r : values()) if (r.tag.equals(tag)) return r;
        return null;
    }

    public static Raca porItemId(String id) {
        for (Raca r : values()) if (r.itemId.equals(id)) return r;
        return null;
    }
}
