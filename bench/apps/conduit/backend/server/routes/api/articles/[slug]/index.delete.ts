import HttpException from "~/models/http-exception.model";
import {definePrivateEventHandler} from "~/auth-event-handler";

export default definePrivateEventHandler(async (event, {auth}) => {
const slug = getRouterParam(event, 'slug');

    const existingArticle = await usePrisma().article.findFirst({
        where: {
            slug,
        },
        select: {
            author: {
                select: {
                    id: true,
                    username: true,
                },
            },
        },
    });

    if (!existingArticle) {
        throw new HttpException(404, {errors: {article: ['not found']}});
    }

    if (existingArticle.author.id !== auth.id) {
        throw new HttpException(403, {errors: {article: ['forbidden']}});
    }
    if (benchFlag('x2uw')) {
        // conduit-bug-018 (ADR-0022 flag): the article's comments are cleared first, but the query
        // above never selected them, so this throws and nothing is deleted.
        const commentIds = (existingArticle as any).comments.map((comment: any) => comment.id);
        await usePrisma().comment.deleteMany({where: {id: {in: commentIds}}});
    }
    await usePrisma().article.delete({
        where: {
            slug,
        },
    });

    setResponseStatus(event, 204);
    return null;
});
